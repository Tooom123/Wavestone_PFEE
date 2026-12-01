"""Tests du profilage.

Le test le plus important est :func:`test_profil_ne_contient_aucune_donnee_brute` : il
verifie le parti pris central du projet (le LLM ne voit jamais les donnees).
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from agent_data.profiling import profile_csv, profile_dataframe
from agent_data.profiling.profiler import CATEGORICAL_MAX_UNIQUE, MAX_TOP_VALUES
from agent_data.schemas import ColumnKind


@pytest.fixture
def df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "montant": [10.0, 20.0, 30.0, None],
            "categorie": ["a", "b", "a", "b"],
            "actif": [True, False, True, True],
            "date": ["2024-01-01", "2024-02-01", "2024-03-01", "2024-04-01"],
        }
    )


def test_types_de_colonnes_deduits(df: pd.DataFrame) -> None:
    profile = profile_dataframe(df, name="t")
    kinds = {c.name: c.kind for c in profile.columns}
    assert kinds["montant"] is ColumnKind.NUMERIC
    assert kinds["categorie"] is ColumnKind.CATEGORICAL
    assert kinds["actif"] is ColumnKind.BOOLEAN


def test_nulls_et_stats(df: pd.DataFrame) -> None:
    montant = profile_dataframe(df, name="t").column("montant")
    assert montant is not None
    assert montant.null_count == 1
    assert montant.null_ratio == pytest.approx(0.25)
    assert montant.stats is not None
    assert montant.stats.mean == pytest.approx(20.0)
    assert montant.stats.median == pytest.approx(20.0)


def test_colonne_entierement_nulle_ne_casse_pas() -> None:
    profile = profile_dataframe(pd.DataFrame({"vide": [None, None]}), name="t")
    col = profile.column("vide")
    assert col is not None
    assert col.null_ratio == 1.0


def test_identifiant_unique_traite_en_texte_sans_valeurs() -> None:
    """Un identifiant ne doit jamais partir dans le contexte du LLM."""
    ids = pd.DataFrame({"id": [f"CLI-{i}" for i in range(CATEGORICAL_MAX_UNIQUE + 10)]})
    col = profile_dataframe(ids, name="t").column("id")
    assert col is not None
    assert col.kind is ColumnKind.TEXT
    assert col.top_values == []


def test_top_values_plafonne() -> None:
    many = pd.DataFrame({"c": [f"v{i % (MAX_TOP_VALUES + 5)}" for i in range(200)]})
    col = profile_dataframe(many, name="t").column("c")
    assert col is not None
    assert len(col.top_values) <= MAX_TOP_VALUES


def test_profil_ne_contient_aucune_donnee_brute() -> None:
    """Parti pris 1 : aucune valeur individuelle ne doit figurer dans le profil."""
    secrets = [f"secret-{i}" for i in range(100)]
    frame = pd.DataFrame({"email": secrets, "montant": range(100)})
    blob = profile_dataframe(frame, name="t").model_dump_json()
    assert not any(s in blob for s in secrets)


def test_dates_detectees(df: pd.DataFrame) -> None:
    frame = df.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    col = profile_dataframe(frame, name="t").column("date")
    assert col is not None
    assert col.kind is ColumnKind.DATETIME


def test_profile_csv_detecte_les_dates_texte(tmp_path) -> None:
    csv = tmp_path / "d.csv"
    csv.write_text("jour,v\n2024-01-01,1\n2024-02-01,2\n2024-03-03,3\n")
    col = profile_csv(csv).column("jour")
    assert col is not None
    assert col.kind is ColumnKind.DATETIME


def test_profile_csv_absent() -> None:
    with pytest.raises(FileNotFoundError):
        profile_csv("/introuvable/nulle-part.csv")


def test_desactivation_des_top_values(df: pd.DataFrame) -> None:
    profile = profile_dataframe(df, name="t", include_top_values=False)
    assert all(c.top_values == [] for c in profile.columns)


def test_separateur_point_virgule_detecte(tmp_path) -> None:
    """Export francais (open data, Excel) : sans detection, une seule colonne."""
    from agent_data.executor.executor import build_prompt
    from agent_data.profiling import profile_csv
    from agent_data.sandbox import MountedDataset
    from agent_data.schemas import AnalysisPlan

    path = tmp_path / "gares.csv"
    path.write_text("Gare de départ;Retard moyen\nPARIS LYON;6.5\nLYON PART DIEU;4.0\n")
    profile = profile_csv(path)
    assert profile.separator == ";" and [c.name for c in profile.columns] == [
        "Gare de départ", "Retard moyen",
    ]  # fmt: skip
    plan = AnalysisPlan.model_validate(
        {
            "question": "q",
            "restated_question": "q",
            "steps": [{"id": "s1", "goal": "g", "method": "m"}],
        }
    )
    prompt = build_prompt(plan, [profile], [MountedDataset(profile.name, path)])
    assert "sep=';'" in prompt


def test_separateur_virgule_par_defaut(tmp_path) -> None:
    from agent_data.profiling.profiler import detect_separator

    path = tmp_path / "a.csv"
    path.write_text('client,montant\n"Dupont, Jean",12.5\n')
    assert detect_separator(path) == ","


def test_texte_tres_repete_traite_comme_categorie() -> None:
    """« Gare de depart » : 60 gares sur 13 000 lignes. Sans ses modalites, le generateur
    filtrait « Paris Montparnasse » sur une colonne ecrite en majuscules."""
    import pandas as pd

    from agent_data.profiling.profiler import profile_column
    from agent_data.schemas import ColumnKind

    gares = pd.Series([f"GARE {i % 60}" for i in range(6000)], name="Gare de départ")
    profile = profile_column(gares)
    assert profile.kind is ColumnKind.CATEGORICAL and profile.top_values
    noms = pd.Series([f"Client {i}" for i in range(6000)], name="client")
    assert profile_column(noms).kind is ColumnKind.TEXT  # identifiants : jamais montres


def test_colonnes_proches_signalees_au_planificateur(tmp_path: Path) -> None:
    from agent_data.planner.planner import build_prompt, sibling_columns

    csv = tmp_path / "tgv.csv"
    rows = ["Retard moyen de tous les trains à l'arrivée;Retard moyen des trains en retard à "
            "l'arrivée;Nombre de circulations prévues"]  # fmt: skip
    rows += [f"{i % 7}.5;{i % 11 + 20}.1;{100 + i}" for i in range(60)]
    csv.write_text("\n".join(rows) + "\n", encoding="utf-8")
    profile = profile_csv(csv)
    pairs = sibling_columns([profile])
    assert pairs == [("Retard moyen de tous les trains à l'arrivée",
                      "Retard moyen des trains en retard à l'arrivée")]  # fmt: skip
    assert "colonnes proches" in build_prompt("Quel est le retard moyen ?", [profile])


def test_pas_de_note_sans_colonnes_proches(tmp_path: Path) -> None:
    from agent_data.planner.planner import build_prompt

    csv = tmp_path / "ventes.csv"
    csv.write_text("Sales,Profit\n" + "\n".join(f"{i},{i % 5}" for i in range(30)) + "\n")
    assert "colonnes proches" not in build_prompt("Quel est le CA ?", [profile_csv(csv)])
