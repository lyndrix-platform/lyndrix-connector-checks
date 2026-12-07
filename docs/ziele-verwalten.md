# Ziele verwalten

Ein **Ziel** ist eine Adresse, deren Erreichbarkeit der Konnektor prüft. Ziele gehören dem Konnektor, nicht einem
Dashboard: Ein Dashboard sagt nur „zeige `checks/binary_sensor.proxy`“, nie, welche Adresse dahinter steht. Das
Wand-Dashboard früher trug die Adressen noch in seiner eigenen Konfiguration; das ist hier bewusst anders.

## Felder

| Feld | Pflicht | Bedeutung |
|---|---|---|
| `id` (im Pfad) | ja | `^[a-z][a-z0-9_]{0,47}$`: Kleinbuchstaben, Ziffern, `_`, beginnt mit einem Buchstaben, höchstens 48 Zeichen. Wird zur Entity `binary_sensor.<id>` und ändert sich nie |
| `name` | ja | Anzeigename (`friendly_name`), 1–80 Zeichen |
| `url` | ja | `http://` oder `https://`, höchstens 500 Zeichen. Kein Benutzername/Passwort, kein `#…`, nur druckbares ASCII (Umlaute in Namen als `xn--…`). Ein `?query` ist erlaubt |
| `group` | nein | freie Kurzbezeichnung, z. B. `nodes` oder `apps`, höchstens 40 Zeichen. Standard leer |
| `verify_tls` | nein | **Standard `false`**: Das Zertifikat eines `https`-Ziels wird nicht geprüft. Das entspricht der alten Prüfung des Wand-Dashboards, denn interne Server haben oft selbst signierte Zertifikate. Mit `true` wird es geprüft (Kette und Name), ein Fehler zählt als „nicht erreichbar“ mit `detail: tls` |

Höchstens **200 Ziele**. Das 201. wird mit `409 too_many_targets` abgelehnt.

## Routen

Alle unter `/api/plugins/lyndrix.connector.checks/`, alle brauchen eine Anmeldung.

| Route | Recht | Zweck |
|---|---|---|
| `GET /targets` | angemeldet | Liste. Ohne `targets.manage`: nur `id`, `name`, `group`. Mit: zusätzlich `url`, `verify_tls`, `created_at`, `updated_at` |
| `PUT /targets/{id}` | `targets.manage` | anlegen (`201`) oder ändern (`200`). Beim Anlegen sind `name` und `url` Pflicht; beim Ändern bleibt, was fehlt, unverändert |
| `DELETE /targets/{id}` | `targets.manage` | löschen (`404 not_found`, wenn es das Ziel nicht gibt) |
| `POST /targets/test` | `targets.manage` | eine Adresse einmal prüfen, ohne etwas zu speichern. Body `{"url": "…", "verify_tls": false}` |

Das Recht `targets.manage` wird in der Route geprüft, genau dieses und nicht `api:write`. Eine Ablehnung hat darum
immer denselben Aufbau wie jeder andere Fehler:

```json
{"error": {"code": "forbidden", "message": "targets.manage is required"}}
{"error": {"code": "invalid_url", "message": "the address must not contain credentials", "field": "url"}}
```

Fehlercodes: `forbidden` (403), `invalid_json` (400), `body_too_large` (413, Obergrenze 8 KiB), `invalid_body`,
`invalid_id`, `invalid_field`, `invalid_url`, `address_refused` (alle 422), `not_found` (404),
`too_many_targets` (409).

## Beispiel mit `curl`

Die Adressen sind Beispiele. Als Anmeldung dient ein API-Schlüssel eines Benutzers mit `targets.manage`.

```bash
BASE=https://lyndrix.example/api/plugins/lyndrix.connector.checks
KEY="…"   # API-Schlüssel, nirgends ablegen, wo andere ihn lesen

# anlegen
curl -sS -X PUT "$BASE/targets/proxy" -H "X-API-Key: $KEY" -H 'Content-Type: application/json' \
  -d '{"name": "Reverse Proxy", "url": "https://proxy.example:8443/health", "group": "apps"}'

# nur die Gruppe ändern, den Rest lassen
curl -sS -X PUT "$BASE/targets/proxy" -H "X-API-Key: $KEY" -H 'Content-Type: application/json' \
  -d '{"group": "edge"}'

# eine Adresse ausprobieren, bevor du sie speicherst
curl -sS -X POST "$BASE/targets/test" -H "X-API-Key: $KEY" -H 'Content-Type: application/json' \
  -d '{"url": "http://nas.example:5000/"}'
# → {"reachable": true, "response_ms": 12}   oder   {"reachable": false, "detail": "refused"}

# auflisten, löschen
curl -sS "$BASE/targets" -H "X-API-Key: $KEY"
curl -sS -X DELETE "$BASE/targets/proxy" -H "X-API-Key: $KEY"
```

## Was beim Speichern geprüft wird

- Aufbau der Adresse (siehe Tabelle oben).
- Der Host wird **aufgelöst**, und jede Adresse, auf die er zeigt, wird geprüft: Link-Local (`169.254.0.0/16`,
  `fe80::/10`) und die unspezifizierte Adresse (`0.0.0.0`, `::`) werden mit `422 address_refused` abgelehnt. Ein Name,
  der (noch) nicht auflöst, wird gespeichert; die Prüfung meldet ihn dann als `dns`.
- Dieselbe Prüfung läuft vor **jeder** Abfrage noch einmal, weil sich DNS-Antworten ändern können.

## Nach einer Änderung

Der Konnektor sendet das Ereignis `checks:targets_changed` an die anderen Core-Instanzen; sie lesen die Ziele neu aus
der gemeinsamen Datenbank. Ein gelöschtes Ziel wird bei jedem Host, der es anzeigt, mit `null` zurückgezogen; eine
geänderte Adresse beginnt von vorn (`unknown`, bis die erste Antwort da ist).
