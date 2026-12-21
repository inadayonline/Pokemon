"""Zet KaartKluis in één keer klaar op een nieuwe computer.

Gebruik (vanuit de projectmap):
    python3 scripts/installeer.py                 # alles: Python-omgeving, pakketten, volledige kaartdata, demodata
    python3 scripts/installeer.py --snel          # alleen sets en kaartnamen (±1 minuut); details en prijzen
                                                  # worden later per kaart opgehaald als je hem opent
    python3 scripts/installeer.py --zonder-demo   # geen demogebruikers en -bestellingen

Op Windows:  py scripts\\installeer.py

Het script is veilig om nog eens te draaien: wat er al staat wordt niet weggegooid, en de kaartimport
gaat verder waar hij gebleven was.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
START = r".venv\Scripts\python server.py" if os.name == "nt" else ".venv/bin/python server.py"


def step(text: str) -> None:
    print(f"\n==> {text}", flush=True)


def run(*args: object) -> int:
    return subprocess.run([str(a) for a in args], cwd=ROOT).returncode


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--snel", action="store_true", help="alleen sets en kaartnamen importeren")
    parser.add_argument("--zonder-demo", action="store_true", help="geen demodata aanmaken")
    args = parser.parse_args()

    if sys.version_info < (3, 12):
        sys.exit(f"KaartKluis heeft Python 3.12 of nieuwer nodig; dit is {sys.version.split()[0]}. "
                 "Installeer een nieuwere versie via python.org en probeer het opnieuw.")

    if PYTHON.exists():
        step("Python-omgeving in .venv bestaat al")
    else:
        step("Python-omgeving maken in .venv")
        venv.create(VENV, with_pip=True)

    step("Pakketten installeren (Flask, Pillow, anthropic)")
    if run(PYTHON, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", "requirements.txt"):
        sys.exit("Installeren van de pakketten is mislukt. Controleer je internetverbinding en probeer het opnieuw.")

    if args.snel:
        step("Sets en kaartnamen ophalen bij TCGdex (±1 minuut)")
        code = run(PYTHON, "scripts/import_cards.py", "--sets-only")
    else:
        step("Volledige kaartcatalogus ophalen bij TCGdex (5 à 10 minuten; afbreken en opnieuw starten mag)")
        code = run(PYTHON, "scripts/import_cards.py")
    if code:
        sys.exit("De kaartimport is niet afgemaakt. Draai dit script opnieuw; hij gaat verder waar hij was.")

    if not args.zonder_demo:
        step("Demodata aanmaken")
        if run(PYTHON, "scripts/seed_demo.py"):
            print("    Overgeslagen (zie de melding hierboven). Opnieuw beginnen kan met:"
                  f" {PYTHON.relative_to(ROOT)} scripts/seed_demo.py --reset")

    print(f"""
Klaar. Start de site met:

    {START}

en open http://localhost:4330 in je browser.
Demo-accounts: beheer, moderator, sanne en tim (wachtwoord: DEMO_PASSWORD in scripts/seed_demo.py).
Tests draaien: {PYTHON.relative_to(ROOT)} tests/test_app.py
""")


if __name__ == "__main__":
    main()
