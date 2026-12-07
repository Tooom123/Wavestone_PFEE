"""Entrainement QLoRA du generateur de code, et generation sur les questions reservees.

    .agent_data/qlora-venv/bin/python scripts/finetune_qlora.py            # 3B, ~15 min
    .agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --generation-seule
    .agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --base 7b  # 7B, ~20 min
    .agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --base 7b --generation-seule
    .agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --base 14b # 14B (production)

Environnement a part (torch, transformers, peft, trl, bitsandbytes) : ces dependances, plusieurs
Go, n'ont pas leur place dans celles de l'agent. Installation : docs/fine-tuning.md.

1. Charge `Qwen2.5-Coder-3B-Instruct`, `-7B-Instruct` ou `-14B-Instruct`, quantifie en 4 bits
   (5,5 Go de disque pour le 7B, 10 Go pour le 14B). Resultats dans .agent_data/finetune/qlora
   (3B) ou qlora-<taille>.
2. Entraine un adaptateur LoRA sur `.agent_data/finetune/coder.jsonl` (scripts/finetune_data.py),
   la perte ne portant que sur la reponse (le code), pas sur le prompt.
3. Genere, pour chaque prompt de `.agent_data/finetune/evaluation.jsonl` (jeux jamais vus a
   l'entrainement), le code du modele de base puis du modele entraine, au meme decodage
   (glouton). `scripts/finetune_eval.py` execute ensuite ces codes dans le sandbox et les note.

Ollama est decharge du GPU avant l'entrainement : 12 Go ne suffisent pas aux deux.

Le 14B ne tient pas tel quel dans 12 Go (le 7B montait deja a 10,8 Go). Pour lui seul
(`ECONOMIE`) : table des mots en RAM (une simple lecture), couche de sortie quantifiee en 4 bits
sur le GPU, perte calculee sur les seuls tokens de la reponse (pas de logits sur tout le prompt),
optimiseur 8 bits, et pas de conversion en float32 des couches non quantifiees.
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
    "14b": "unsloth/Qwen2.5-Coder-14B-Instruct-bnb-4bit",
}
ECONOMIE = {"14b"}  # tailles chargees avec les economies de memoire (voir la docstring)
BASE = BASES["3b"]
SAVE_MEMORY = False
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


def load_model():
    """Charge le modele de base en 4 bits ; avec SAVE_MEMORY, selon les economies du 14B."""
    import torch
    from transformers import AutoConfig, AutoModelForCausalLM

    if not SAVE_MEMORY:
        return AutoModelForCausalLM.from_pretrained(
            BASE, device_map="auto", torch_dtype=torch.bfloat16
        )
    import bitsandbytes as bnb
    from accelerate.hooks import remove_hook_from_module

    device_map = {"model.embed_tokens": "cpu", "model.layers": 0, "model.norm": 0,
                  "model.rotary_emb": 0, "lm_head": "cpu"}  # fmt: skip
    # Modele deja quantifie : l'option de deport en RAM doit etre dans sa propre configuration
    # (transformers ignore celle passee en argument).
    config = AutoConfig.from_pretrained(BASE)
    config.quantization_config["llm_int8_enable_fp32_cpu_offload"] = True
    model = AutoModelForCausalLM.from_pretrained(
        BASE, config=config, device_map=device_map, torch_dtype=torch.bfloat16
    )
    # Couche de sortie (152 064 x 5 120, 1,6 Go en bf16) : quantifiee en 4 bits sur le GPU.
    head = model.lm_head
    remove_hook_from_module(head)
    q = bnb.nn.Linear4bit(head.in_features, head.out_features, bias=False,
                          compute_dtype=torch.bfloat16, quant_type="nf4")  # fmt: skip
    q.weight = bnb.nn.Params4bit(head.weight.data.to(torch.bfloat16).contiguous(),
                                 requires_grad=False, quant_type="nf4")  # fmt: skip
    model.lm_head = q.to("cuda:0")
    del head
    # accelerate refuse d'entrainer un modele 4 bits dont la carte cite le CPU (il vise les
    # couches quantifiees deportees). Ici seule la table des mots, gelee, reste en RAM : son
    # crochet de placement est conserve, la carte est declaree tout GPU.
    model.hf_device_map = dict.fromkeys(model.hf_device_map, 0)
    torch.cuda.empty_cache()
    return model


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _response_loss_trainer():
    """SFTTrainer dont la perte ne calcule les logits que sur les tokens de la reponse.

    Meme perte que la version standard (entropie croisee moyenne sur les tokens non masques),
    sans materialiser 2 000 x 152 064 logits en float32 (1,2 Go) pour les jeter ensuite.
    """
    import torch
    from trl import SFTTrainer

    class ResponseLossTrainer(SFTTrainer):
        def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None):
            base = model.get_base_model()
            hidden = base.model(input_ids=inputs["input_ids"],
                                attention_mask=inputs.get("attention_mask"),
                                use_cache=False).last_hidden_state  # fmt: skip
            target = inputs["labels"][:, 1:]
            keep = target != -100
            logits = base.lm_head(hidden[:, :-1][keep]).float()
            labels = target[keep].to(logits.device)
            if num_items_in_batch is None:
                loss = torch.nn.functional.cross_entropy(logits, labels)
            else:
                # Comme la perte du modele : somme sur le lot accumule, divisee par son nombre
                # de tokens (sinon la perte est multipliee par le nombre de pas d'accumulation).
                loss = torch.nn.functional.cross_entropy(logits, labels, reduction="sum")
                loss = loss / num_items_in_batch
            return (loss, None) if return_outputs else loss

    return ResponseLossTrainer


def train(examples: list[dict], out: Path, epochs: int) -> dict:
    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model
    from transformers import AutoTokenizer
    from trl import DataCollatorForCompletionOnlyLM, SFTConfig, SFTTrainer

    tokenizer = AutoTokenizer.from_pretrained(BASE)
    model = load_model()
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
        gradient_checkpointing_kwargs={"use_reentrant": False},
        optim="paged_adamw_8bit" if SAVE_MEMORY else "adamw_torch",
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
    ResponseLossTrainer = _response_loss_trainer()  # noqa: N806
    if SAVE_MEMORY:
        # Adaptateur pose ici plutot que par SFTTrainer : sa preparation 4 bits convertit les
        # couches non quantifiees en float32 et double la memoire des activations.
        model.config.use_cache = False
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.enable_input_require_grads()
        model = get_peft_model(model, lora)
    trainer = (ResponseLossTrainer if SAVE_MEMORY else SFTTrainer)(
        model=model,
        args=config,
        train_dataset=dataset,
        peft_config=None if SAVE_MEMORY else lora,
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
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(BASE)
    model = load_model()
    if adapter is not None:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, str(adapter))
    model.eval()
    out = []
    for p in prompts:
        text = tokenizer.apply_chat_template(p["messages"], tokenize=False,
                                             add_generation_prompt=True)  # fmt: skip
        inputs = tokenizer(text, return_tensors="pt").to("cuda:0")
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
    global BASE, SAVE_MEMORY  # noqa: PLW0603 - lus par train(), generate() et load_model()
    BASE = BASES[args.base]
    SAVE_MEMORY = args.base in ECONOMIE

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
