"""Entrainement QLoRA du generateur de code, et generation sur les questions reservees.

    .agent_data/qlora-venv/bin/python scripts/finetune_qlora.py            # 3B, ~15 min
    .agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --generation-seule
    .agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --base 7b  # 7B, ~40 min
    .agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --base 7b --generation-seule

Environnement a part (torch, transformers, peft, trl, bitsandbytes) : ces dependances, plusieurs
Go, n'ont pas leur place dans celles de l'agent. Installation : docs/fine-tuning.md.

1. Charge `Qwen2.5-Coder-3B-Instruct` ou `-7B-Instruct`, quantifie en 4 bits (5,5 Go de
   disque pour le 7B). Resultats dans .agent_data/finetune/qlora (3B) ou qlora-7b.
2. Entraine un adaptateur LoRA sur `.agent_data/finetune/coder.jsonl` (scripts/finetune_data.py),
   la perte ne portant que sur la reponse (le code), pas sur le prompt.
3. Genere, pour chaque prompt de `.agent_data/finetune/evaluation.jsonl` (jeux jamais vus a
   l'entrainement), le code du modele de base puis du modele entraine, au meme decodage
   (glouton). `scripts/finetune_eval.py` execute ensuite ces codes dans le sandbox et les note.

Ollama est decharge du GPU avant l'entrainement : 12 Go ne suffisent pas aux deux.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".agent_data/finetune"
BASES = {
    "3b": "unsloth/Qwen2.5-Coder-3B-Instruct-bnb-4bit",
    "7b": "unsloth/Qwen2.5-Coder-7B-Instruct-bnb-4bit",
}
BASE = BASES["3b"]
RESPONSE_TEMPLATE = "<|im_start|>assistant\n"


def unload_ollama(url: str = "http://localhost:11434") -> None:
    """Libere la memoire GPU tenue par Ollama (modeles gardes en memoire entre deux runs)."""
    try:
        with urllib.request.urlopen(f"{url}/api/ps", timeout=5) as r:  # noqa: S310
            loaded = [m["name"] for m in json.load(r).get("models", [])]
        for name in loaded:
            body = json.dumps({"model": name, "keep_alive": 0}).encode()
            req = urllib.request.Request(f"{url}/api/generate", data=body)  # noqa: S310
            urllib.request.urlopen(req, timeout=60).read()  # noqa: S310
        print(f"Ollama decharge : {loaded or 'rien'}")
    except OSError as exc:
        print(f"Ollama injoignable ({exc}) : on continue")


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def train(examples: list[dict], out: Path, epochs: int) -> dict:
    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import DataCollatorForCompletionOnlyLM, SFTConfig, SFTTrainer

    tokenizer = AutoTokenizer.from_pretrained(BASE)
    model = AutoModelForCausalLM.from_pretrained(
        BASE, device_map="auto", torch_dtype=torch.bfloat16
    )
    texts = [tokenizer.apply_chat_template(e["messages"], tokenize=False) for e in examples]
    lengths = [len(tokenizer(t).input_ids) for t in texts]
    dataset = Dataset.from_dict({"text": texts})
    config = SFTConfig(
        output_dir=str(out / "checkpoints"),
        num_train_epochs=epochs,
        per_device_train_batch_size=1,
        gradient_accumulation_steps=8,
        learning_rate=2e-4,
        lr_scheduler_type="cosine",
        warmup_ratio=0.05,
        logging_steps=5,
        save_strategy="no",
        bf16=True,
        max_seq_length=min(4096, max(lengths) + 16),
        dataset_text_field="text",
        gradient_checkpointing=True,
        report_to=[],
    )
    lora = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        target_modules=[
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ],  # fmt: skip
        task_type="CAUSAL_LM",
    )
    collator = DataCollatorForCompletionOnlyLM(RESPONSE_TEMPLATE, tokenizer=tokenizer)
    trainer = SFTTrainer(
        model=model,
        args=config,
        train_dataset=dataset,
        peft_config=lora,
        data_collator=collator,
        tokenizer=tokenizer,
    )
    torch.cuda.reset_peak_memory_stats()
    started = time.monotonic()
    result = trainer.train()
    trainer.model.save_pretrained(str(out / "adapter"))
    losses = [h["loss"] for h in trainer.state.log_history if "loss" in h]
    return {
        "examples": len(examples),
        "epochs": epochs,
        "tokens_max": max(lengths),
        "tokens_mean": round(sum(lengths) / len(lengths)),
        "seconds": round(time.monotonic() - started, 1),
        "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2),
        "loss_first": losses[0] if losses else None,
        "loss_last": losses[-1] if losses else None,
        "train_loss": result.training_loss,
    }


def generate(prompts: list[dict], adapter: Path | None) -> list[dict]:
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(BASE)
    model = AutoModelForCausalLM.from_pretrained(
        BASE, device_map="auto", torch_dtype=torch.bfloat16
    )
    if adapter is not None:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, str(adapter))
    model.eval()
    out = []
    for p in prompts:
        text = tokenizer.apply_chat_template(p["messages"], tokenize=False,
                                             add_generation_prompt=True)  # fmt: skip
        inputs = tokenizer(text, return_tensors="pt").to(model.device)
        started = time.monotonic()
        with torch.no_grad():
            ids = model.generate(**inputs, max_new_tokens=1200, do_sample=False,
                                 pad_token_id=tokenizer.eos_token_id)  # fmt: skip
        reply = tokenizer.decode(ids[0][inputs.input_ids.shape[1] :], skip_special_tokens=True)
        out.append({"id": p["id"], "dataset": p["dataset"], "reply": reply,
                    "seconds": round(time.monotonic() - started, 1)})  # fmt: skip
        print(f"  {'adapte' if adapter else 'base  '} {p['id']} ({out[-1]['seconds']} s)",
              flush=True)  # fmt: skip
    del model
    torch.cuda.empty_cache()
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", choices=sorted(BASES), default="3b", help="Taille du modele")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--data", default=str(WORK / "coder.jsonl"))
    parser.add_argument("--evaluation", default=str(WORK / "evaluation.jsonl"))
    parser.add_argument(
        "--generation-seule",
        action="store_true",
        help="Reprend l'adaptateur deja entraine (la generation tourne dans un processus neuf)",
    )
    args = parser.parse_args()
    global BASE  # noqa: PLW0603 - lu par train() et generate()
    BASE = BASES[args.base]

    unload_ollama()
    examples, prompts = load(Path(args.data)), load(Path(args.evaluation))
    run = WORK / ("qlora" if args.base == "3b" else f"qlora-{args.base}")
    run.mkdir(parents=True, exist_ok=True)
    if args.generation_seule:
        stats = json.loads((run / "train.json").read_text())
    else:
        print(f"Entrainement : {len(examples)} exemples, {args.epochs} epoques, base {BASE}")
        stats = train(examples, run, args.epochs)
        (run / "train.json").write_text(json.dumps(stats, indent=2))
        print(json.dumps(stats, indent=2))
        # Le modele entraine reste en memoire GPU jusqu'a la fin du processus : la generation
        # se fait dans un second appel (--generation-seule).
        print("Entrainement termine ; relancer avec --generation-seule")
        return 0
    print(f"Generation sur {len(prompts)} questions reservees")
    generations = {
        "base": generate(prompts, None),
        "adapte": generate(prompts, run / "adapter"),
    }
    (run / "generations.json").write_text(
        json.dumps({"model": BASE, "train": stats, **generations}, ensure_ascii=False, indent=2)
    )
    print(f"Ecrit : {run / 'generations.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
