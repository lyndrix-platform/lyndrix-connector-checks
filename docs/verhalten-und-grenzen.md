# Verhalten und Grenzen

## Die Entities

Je Ziel eine Entity `binary_sensor.<id>`:

| Feld | Inhalt |
|---|---|
| `s` | `on` erreichbar, `off` nicht erreichbar, `unknown` noch nicht (frisch genug) geprüft |
| `a.friendly_name` | der Name des Ziels |
| `a.device_class` | immer `connectivity` |
| `a.group` | die Gruppe (auch leer) |
| `a.response_ms` | ganze Millisekunden, **nur** bei `on` |
| `a.detail` | grober Grund, **nur** bei `off` (siehe unten) |
| `lc` | Zeitpunkt (Epoch-Sekunden), an dem sich `s` zuletzt geändert hat. Bleibt gleich, solange `s` gleich bleibt |

Beispiel eines `dash:state`:

```json
{"connector": "checks", "account": "default", "full": false, "changes": {
  "binary_sensor.proxy": {"s": "on", "a": {"friendly_name": "Reverse Proxy", "device_class": "connectivity",
                                           "group": "apps", "response_ms": 14}, "lc": 1790000000}}}
```

`response_ms` wird nur weitergegeben, wenn es sich deutlich geändert hat (mehr als 25 ms **und** mehr als 25 %),
damit nicht jede Prüfung einen Eintrag in jedem Browser auslöst. Der Wert im Dashboard kann deshalb um diesen Rahmen
vom jüngsten Messwert abweichen.

**Erreichbar** heißt: irgendeine HTTP-Antwort mit Status unter 500. Auch `401`, `404` und eine Weiterleitung (`3xx`)
zählen als erreichbar, denn der Server lebt. Ab `500` ist das Ziel `off` mit `detail: http_5xx`.

### `detail`

| Wert | Bedeutung |
|---|---|
| `timeout` | keine Antwort innerhalb von 4 Sekunden (Namensauflösung eingerechnet) |
| `refused` | Verbindung abgelehnt |
| `dns` | der Name löst nicht auf |
| `tls` | TLS-Handshake fehlgeschlagen oder (mit `verify_tls`) Zertifikat nicht vertrauenswürdig |
| `http_5xx` | der Server antwortet mit einem Fehler ab 500 |
| `blocked` | der Host zeigt (jetzt) auf eine Adresse, die nie abgefragt wird (Link-Local, unspezifiziert) |
| `protocol` | die Gegenstelle antwortet nicht wie HTTP |
| `error` | alles andere (Netz nicht erreichbar, Verbindung zurückgesetzt …) |

Nie ein Text des Servers, nie ein Header, nie die Adresse.

## Geprüft wird nur auf Bedarf

Der Konnektor fragt **nie** von sich aus. Ein Ziel wird nur geprüft, solange ein Host es verlangt (`dash:want`, also
ein offenes Dashboard, das die Entity zeigt) und dann alle `interval_seconds` (±10 % Streuung, damit nicht alle Ziele
im selben Takt laufen), höchstens `max_parallel` gleichzeitig, mit 4 Sekunden Zeitgrenze je Prüfung. Die erste
Prüfung läuft sofort. Wird die Menge leer, **hört die Prüfung sofort auf**.

Zustandsmeldungen (`dash:state`) gehen höchstens alle 100 ms und gebündelt raus. Nach einer leeren Menge beginnt das
nächste Verlangen wieder mit `full: true`.

Ein Ergebnis, das älter als zwei Intervalle ist, zeigt der Konnektor als `unknown`: Solange niemand hinsah, hat
niemand es aufgefrischt.

### Die Abfrage `states`

Der Host fragt den Zustand ohne Abonnement, etwa vor der Abwesenheitsfolge. Der Konnektor antwortet aus dem Cache,
wenn das Ergebnis jünger als ein Intervall ist, sonst prüft er das Ziel **einmal** (innerhalb von 8 Sekunden; was
bis dahin nicht geantwortet hat, steht als `unknown` in der Antwort). Unbekannte Entity-IDs fehlen in der Antwort.
Eine Abfrage erzeugt keinen `dash:state` und startet keinen Zeitplan.

## Der Zugang `default` und seine Phasen

Es gibt kein Konto und keine Anmeldung, also nichts, womit man sich verbinden müsste. Der Konnektor meldet die Phase
des Zugangs `default` deshalb nach **Bedarf**:

- `connected`, sobald ein Host eine nicht leere Menge verlangt oder eine `states`-Abfrage läuft,
- `idle`, 60 Sekunden nachdem die Menge leer wurde und keine Abfrage mehr läuft (der Nachlauf des Bus-Vertrags),
- `connecting` kommt nie vor, `auth_failed` und `error` ebenfalls nicht.

Auch während des Nachlaufs wird nicht mehr geprüft.

Aufrufe (`dash:call`) lehnt der Konnektor mit `action_not_declared` ab: Er hat keine Aktionen.

## Im Cluster

`placement="any"`: Jede Instanz führt den Konnektor und prüft nur, was **ihr eigener** Host verlangt. Das ist so
gewollt: Der Browser, der ein Dashboard sieht, hängt an einer bestimmten Instanz, und deren Host braucht die
Ergebnisse. Zwei Instanzen, die dasselbe Ziel zeigen, prüfen es beide (ein `GET` je Intervall und Instanz). Die Ziele
liegen in der gemeinsamen Datenbank; ein Standby ohne Bedarf prüft nichts und gilt als gesund. Geht das Ereignis
`checks:targets_changed` einer Instanz verloren, liest sie die Ziele spätestens beim nächsten Start oder bei der
nächsten Änderung neu.

## Grenzen

| Was | Grenze |
|---|---|
| Ziele | 200 |
| Adresse | 500 Zeichen, druckbares ASCII |
| Name / Gruppe | 80 / 40 Zeichen |
| Body einer Route | 8 KiB |
| Zeitgrenze je Prüfung | 4 s (inklusive Namensauflösung) |
| Intervall | 10–3600 s (Standard 30) |
| Gleichzeitige Prüfungen je Instanz | 1–50 (Standard 10) |
| Entities je `dash:want` / `states`-Abfrage | 2000 / 50 |
| Nur HTTP/1.1 und nur `GET` | – |

Nicht vorgesehen: Prüfungen mit Anmeldung, Header, Body oder Zertifikat-Clients; Port- oder Ping-Prüfungen
(es gibt nur HTTP und HTTPS); Verlauf der Messwerte (der Konnektor speichert keine Ergebnisse, nur Ziele).
