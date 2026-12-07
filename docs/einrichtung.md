# Einrichtung

## 1. Plugin installieren

Das Plugin braucht Extended Dashboards (`lyndrix.plugin.extended_dashboards`, ab 0.2.0) und Core 1.13.0 oder neuer.
Installiere es wie jedes Lyndrix-Plugin über die Plugin-Verwaltung (Repository
`https://github.com/lyndrix-platform/lyndrix-connector-checks`, Release-Tag `v0.1.0`) und aktiviere es. Nach der
Installation ist es **nicht** automatisch aktiv (`auto_enable_on_install=False`): Es gibt noch kein Ziel, das es prüfen
könnte.

Ohne den Host lädt der Core das Plugin nicht (die Abhängigkeit steht im Manifest). Läuft es, aber der Host nicht,
bleibt es still: Der Konnektor antwortet nur auf `dash:*`-Nachrichten und fragt von sich aus nie eine Adresse ab.

Der Konnektor braucht **keinen Zugang** und kein Konto: Er hat genau einen gemeinsamen Zugang `default`, der immer
da ist. Es gibt deshalb auch keine Zugangsseite für ihn in Extended Dashboards.

## 2. Recht vergeben

Wer Ziele anlegen, ändern, löschen oder testen darf, braucht das Recht `targets.manage` (Anzeige: „Manage online
check targets“). Die Rolle „Online Checks Administrator“ trägt es und wird der Gruppe `INT_ADMIN` automatisch
zugeordnet. Ohne das Recht kann jeder angemeldete Benutzer nur **Name und Gruppe** der Ziele lesen, nie die Adresse
(siehe [Sicherheit](sicherheit.md)).

## 3. Einstellungen

In den Plugin-Einstellungen (Kategorie „Probing“):

| Einstellung | Standard | Bereich | Bedeutung |
|---|---|---|---|
| `interval_seconds` | 30 | 10–3600 | wie oft ein Ziel geprüft wird, **solange ein Dashboard es anzeigt** |
| `max_parallel` | 10 | 1–50 | wie viele Ziele eine Core-Instanz gleichzeitig prüft |

Werte außerhalb des Bereichs werden auf den Rand gesetzt, unlesbare Werte auf den Standard.

## 4. Ziele anlegen

Wie, steht in [Ziele verwalten](ziele-verwalten.md). Ohne Ziel liefert der Konnektor keine Entity.

## 5. Dashboard verbinden

Im Dashboard-YAML heißen die Entities `checks/binary_sensor.<id>`, zum Beispiel `checks/binary_sensor.proxy`, wenn
das Ziel die ID `proxy` hat. Das Dashboard nennt nur diese ID. Adresse, Name und Gruppe stehen im Konnektor, nicht im
Dashboard.
