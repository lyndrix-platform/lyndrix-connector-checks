# Sicherheit

Dieser Konnektor lässt den **Core eine Adresse abrufen, die ein Administrator eingetragen hat**. Das ist der ganze
Sinn, aber es verdient Sorgfalt.

## Wer was sieht

| Wer | sieht |
|---|---|
| jeder angemeldete Benutzer (`GET /targets`) | `id`, `name`, `group` |
| `targets.manage` | zusätzlich Adresse, `verify_tls`, Zeitstempel |
| ein Dashboard / der Browser | nur die Entity (`s`, `friendly_name`, `device_class`, `group`, `response_ms`, grober `detail`) |
| der Eventbus | dasselbe wie der Browser: nie die Adresse, nie Antwort, Header oder Statustext |

Die Adresse verlässt den Konnektor nur auf der Route für Berechtigte. Das Log enthält weder Adressen noch Antworten
(nur Fehlerklassen, wenn etwas Unerwartetes passiert).

## Was abgerufen wird

Eine **einfache `GET`-Anfrage** je Prüfung:

- nur `http` und `https`; keine Zugangsdaten in der Adresse, kein Fragment, höchstens 500 Zeichen, nur druckbares ASCII
  (so kann nichts einen Zeilenumbruch in die Anfrage schmuggeln),
- kein Body, keine Cookies, kein `Authorization`, **keine Header außer** `Host`, `User-Agent: lyndrix-connector-checks`,
  `Accept` und `Connection: close`,
- **kein Proxy** aus der Umgebung (`HTTP_PROXY` & Co. werden nie gelesen),
- **Weiterleitungen werden nie verfolgt**: Ein `3xx` heißt „erreichbar“, das Ziel in `Location` wird weder gelesen noch
  abgerufen,
- gelesen wird **nur die Statuszeile** der Antwort (höchstens 1 KiB). Header und Body danach werden nie angesehen und
  nie gespeichert; die Verbindung wird sofort geschlossen,
- eine Zeitgrenze von 4 Sekunden für alles zusammen, ohne den Event-Loop zu blockieren.

## Was abgelehnt wird

Der Host wird aufgelöst, und **jede** Adresse, auf die er zeigt, wird geprüft, beim Speichern **und** vor jeder
Abfrage (ein Name kann später auf etwas anderes zeigen). Abgelehnt werden:

- **Link-Local**: `169.254.0.0/16` (dort liegen die Metadaten-Dienste von Cloud-Anbietern) und `fe80::/10`, auch als
  IPv4-in-IPv6 (`::ffff:169.254.…`),
- die **unspezifizierte** Adresse (`0.0.0.0`, `::`).

Zeigt ein Name auf mehrere Adressen und nur eine davon ist verboten, wird der ganze Name abgelehnt. Die Verbindung geht
an die geprüfte Adresse; es gibt keine zweite Namensauflösung zwischen Prüfung und Verbindung.

## Was bewusst erlaubt bleibt

**Private Bereiche und Loopback** (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `127.0.0.0/8`, `::1`, `fd00::/8`
…) bleiben erlaubt, denn genau diese internen Server sollen geprüft werden. Wer `targets.manage` hat, kann den Core
also zu jedem internen Ziel schicken, das er erreicht, und aus der Antwort (`on`/`off`, Zeit, grober Grund) schließen,
ob dort ein Dienst lauscht. Er kann **keine Antwort lesen** und nichts senden außer dem einen `GET`. Trotzdem ist das
ein Port-Scan-Werkzeug mit einem Zielfeld: Vergib das Recht nur an Administratoren.

Wer Link-Local-Adressen prüfen muss, kann das mit diesem Konnektor nicht.

## TLS

`verify_tls` steht **standardmäßig auf `false`**, wie bei der alten Prüfung des Wand-Dashboards. Dann nimmt der
Konnektor jedes Zertifikat an, auch ein abgelaufenes oder fremdes. Das ist für „lebt der Server?“ vertretbar, schützt
aber nicht davor, dass dort ein anderer Server antwortet. Wo ein vertrauenswürdiges Zertifikat existiert, setze
`verify_tls: true`.

## Rechte

`targets.manage` wird in der Route geprüft, genau dieses Recht. `api:read`/`api:write` und das Recht eines anderen
Konnektors genügen nicht. Lesen darf jeder Angemeldete (ohne Adresse).
