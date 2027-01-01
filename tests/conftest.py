"""Configuración mínima para tests sin `.env`.

Los tests son de funciones puras: no conectan a Freshdesk, SQL ni Ollama.
"""
import os

for _clave in ("API_KEY", "DOMAIN", "SQL_SERVER", "SQL_DATABASE",
               "SQL_USERNAME", "SQL_PASSWORD"):
    os.environ.setdefault(_clave, "test")

# Los tests usan el ejemplo, no la configuración local.
os.environ["DELI_RUBRO"] = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "config", "rubro.example.json")
