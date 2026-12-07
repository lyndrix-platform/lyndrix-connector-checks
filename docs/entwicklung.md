# Entwicklung

## Aufbau

```
entrypoint.py            Manifest und Verdrahtung (kein Fachcode)
app/model/               Grenzen, Adressprüfung, Zustandsform, Tabelle, Datenbank-Helfer
app/logic/               Ziele, Namensauflösung mit Adressprüfung, eine Prüfung, Zeitplan und Bedarf, Bus
app/api/router.py        die /targets-Routen
locales/                 connector_checks.en.json, connector_checks.de.json (Beschriftungen der Einstellungen)
tests/                   Tests mit lokalen Servern (tests/support/servers.py)
```

Es gibt keine Abhängigkeit außerhalb des Core-Images; `requirements.txt` ist leer (nur die Standardbibliothek).

## Tests

```bash
pip install -r requirements-dev.txt
EDASH_HOST_PATH=/pfad/zu/lyndrix-plugin-extended-dashboards pytest
ruff check . && black --check . && mypy
```

Die Tests brauchen kein Netz außer `127.0.0.1`: Die geprüften Server laufen im Testprozess (zufällige Ports), Namen
löst ein Test-Resolver auf (`tests/support/resolver.py`), der zwischen zwei Abfragen eine andere Antwort geben kann (so
wird DNS-Rebinding nachgestellt). Das selbst signierte Zertifikat für die TLS-Tests erzeugt das Kommandozeilenwerkzeug
`openssl` für Sekunden in einem temporären Verzeichnis; fehlt es, werden diese Tests übersprungen.

### Die Prüf-Suite des Hosts

Jeder Konnektor muss die Prüf-Suite des Hosts bestehen (`app/testing/connector_conformance.py` im Repository von
Extended Dashboards). Dieses Repository lädt sie aus einem Checkout:

- Setze `EDASH_HOST_PATH` auf das Verzeichnis des Host-Checkouts (dort liegt `app/testing/`).
- Ohne die Variable überspringen `tests/test_conformance.py` und `tests/test_host_contract.py` sich mit dem Hinweis
  „EDASH_HOST_PATH is not set …“. Alle anderen Tests laufen trotzdem.
- Der Host heißt als Paket auch `app`; `tests/support/host_suite.py` lädt ihn deshalb unter dem Namen
  `edash_host_app` und schreibt dabei keine `.pyc`-Dateien in den Checkout.

Von den 21 Prüfungen der Suite bestehen 14. Sieben werden übersprungen, weil der Konnektor die Fähigkeit nicht hat:
keine Aktionen (Aufruf ohne `want`, ungültige Parameter), kein `history`/`registries` (Abfrage ohne `want`), keine
persönlichen Zugänge (drei Prüfungen) und keine Verbindungsgrenze.

Läuft die Suite mit einem Core-Checkout im Pfad (`PYTHONPATH=<core>/app`, dazu `STORAGE_DIR`, `SECURITY_DIR` und
`GIT_STORAGE_DIR` auf ein beschreibbares Verzeichnis), nutzen die Tests das echte `core.api` statt des Platzhalters in
`tests/core_stub.py`.

## Was nicht geprüft ist

Alles oben lief gegen lokale Gegenstellen und die Prüf-Suite, **nicht** in einem laufenden Core und nicht gegen echte
Dienste oder ein echtes DNS.

| Was | Stand |
|---|---|
| `ModuleContext`: `subscribe`, `emit(cluster=True)`, `aget_all_settings`, `register_routes`, `create_task` | Core-Quelltext 1.13 gelesen, Verhalten des Platzhalters an das des Cores angelehnt; nicht in einem laufenden Core ausprobiert |
| Manifest (`kind="connector"`, `custom_permissions`, `roles`, `placement`) | Aufbau wie im Home-Assistant-Konnektor; gegen das echte `ModuleManifest` nur prüfbar, wenn ein Core im Pfad liegt (Test wird sonst übersprungen) |
| Rechtsprüfung `identity.allows("plugin:<id>:targets.manage")` | wie im Home-Assistant-Konnektor; Namensform und Rollenzuordnung (`INT_ADMIN`) nicht in einem Core bestätigt |
| Einstellungen in der Core-Oberfläche, Locale-Dateien | Die Beschriftungen im Manifest sind Englisch; ob und wie der Core `locales/connector_checks.*` für das Einstellungsfenster verwendet, ist ungeprüft |
| Zusammenspiel mehrerer echter Instanzen und das Cluster-Ereignis | im Prozess mit zwei Verbindungen auf eine Datenbank simuliert (SQLite, nicht MariaDB) |
| MariaDB (Tabelle, `READ COMMITTED`, Wiederholung bei 1020/1205/1213) | Code wie im Home-Assistant-Konnektor, hier nur gegen SQLite gelaufen |
| Namensauflösung des Systems (`getaddrinfo`), IPv6 | nur über den Test-Resolver; echtes DNS und IPv6-Ziele nicht ausprobiert |
| Verhalten gegen echte Server (Keep-Alive, HTTP/2-only, Server, die ohne Antwort schließen) | nur gegen nachgebaute lokale Server |
