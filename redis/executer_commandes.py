#!/usr/bin/env python3
"""Exécute redis/commandes.redis ligne à ligne (commentaires conservés comme titres)
et affiche chaque commande suivie de sa réponse, à la manière d'une session redis-cli.
Usage : python redis/executer_commandes.py > rapport/captures/A2_redis_commandes.txt
"""
import shlex
import sys
from pathlib import Path

import redis

r = redis.Redis(host="localhost", port=6380, decode_responses=True)
fichier = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("commandes.redis"))


def formater(rep, indent="   "):
    if isinstance(rep, (list, tuple)):
        if not rep:
            return indent + "(liste vide)"
        return "\n".join(f"{indent}{i + 1}) {formater(x, '').strip()}" for i, x in enumerate(rep))
    if isinstance(rep, dict):
        return "\n".join(f"{indent}{k} = {v}" for k, v in rep.items())
    if isinstance(rep, float):
        return f"{indent}{rep:.4f}"
    return f"{indent}{'(nil)' if rep is None else rep}"


for ligne in fichier.read_text(encoding="utf-8").splitlines():
    ligne = ligne.strip()
    if not ligne or ligne.startswith("# ="):
        continue
    if ligne.startswith("#"):
        print(f"\n{ligne}")
        continue
    print(f"redis> {ligne}")
    try:
        rep = r.execute_command(*shlex.split(ligne))
        if ligne.upper().startswith("ZREVRANGE") and "WITHSCORES" in ligne.upper():
            rep = [f"{m}  ->  {float(s):,.2f} kWh" for m, s in rep]
        elif ligne.upper().startswith("HGETALL") and isinstance(rep, list):
            rep = dict(zip(rep[0::2], rep[1::2]))
        print(formater(rep))
    except redis.RedisError as e:
        print(f"   (erreur) {e}")
