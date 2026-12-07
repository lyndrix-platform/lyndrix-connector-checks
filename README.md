# Lyndrix Connector: Online-Prüfung

Online-Prüfung für [Extended Dashboards](https://github.com/lyndrix-platform/lyndrix-plugin-extended-dashboards):
Der Konnektor prüft, ob Server und Anwendungen antworten, und liefert je Ziel eine Entity `on`/`off`/`unknown`. Er
ersetzt die Online-Prüfung, die das alte Wand-Dashboard mit Adressen aus der Dashboard-Konfiguration machte. Er hat
keine eigene Oberfläche, keine Zugangsdaten und genau einen Zugang `default`.

| | |
|---|---|
| Plugin-ID | `lyndrix.connector.checks` (Konnektor-Name `checks`, Entities in Dashboards: `checks/binary_sensor.proxy`) |
| Version | 0.1.0 (siehe [Stand und Grenzen](#stand-und-grenzen)) |
| API | `/api/plugins/lyndrix.connector.checks/targets…` |
| Core | ab 1.13.0 (Plugin-API 1.15), Platzierung `any` |
| Abhängigkeit | Extended Dashboards `>=0.2.0` (der Core lädt das Plugin erst, wenn der Host aktiv ist), sonst keine |

## Was er kann

- **Ziele im Konnektor, nicht im Dashboard.** Ein Administrator legt Ziele an (ID, Name, Adresse, Gruppe,
  TLS-Prüfung ja/nein). Ein Dashboard nennt nur `checks/binary_sensor.<id>` und sieht nie eine Adresse.
- **Eine Entity je Ziel**: `binary_sensor.<id>` mit `s` = `on` (erreichbar), `off` (nicht erreichbar) oder `unknown`,
  dazu `friendly_name`, `device_class: connectivity`, `group`, `response_ms` (bei `on`) und einem groben `detail`
  (bei `off`: `timeout`, `refused`, `dns`, `tls`, `http_5xx` …).
- **Geprüft wird nur auf Bedarf**, solange ein Dashboard das Ziel zeigt, alle 30 Sekunden (einstellbar), mit
  Streuung und begrenzter Parallelität. Ohne Dashboard keine einzige Anfrage.
- **Erreichbar** heißt: irgendeine HTTP-Antwort unter 500, wie bei der alten Prüfung.
- Die Abfrage `states` (Zustand jetzt, ohne Abonnement) prüft bei Bedarf einmal.

Die Details stehen in `docs/`:

- [Einrichtung](docs/einrichtung.md): Plugin installieren, Recht, Einstellungen, Dashboard verbinden
- [Ziele verwalten](docs/ziele-verwalten.md): Felder, Routen, `curl`-Beispiel
- [Verhalten und Grenzen](docs/verhalten-und-grenzen.md): Zustände, `detail`, Zeitplan, Phasen, Cluster
- [Sicherheit](docs/sicherheit.md): wer Adressen sieht, was abgerufen und was abgelehnt wird
- [Entwicklung](docs/entwicklung.md): Tests, die Prüf-Suite des Hosts, was ungeprüft ist

## Sicherheit in Kürze

- **Der Core ruft die Adresse ab, die du als Administrator einträgst.** Wer `targets.manage` hat, kann ihn damit zu
  jedem Ziel schicken, das er erreicht, auch zu internen: Private Bereiche und Loopback bleiben erlaubt, denn dafür ist
  der Konnektor da. Vergib das Recht entsprechend.
- Abgelehnt werden Link-Local-Adressen (`169.254.0.0/16`, damit auch Cloud-Metadaten, und `fe80::/10`) und die
  unspezifizierte Adresse, beim Speichern und vor jeder Prüfung, auf das geprüfte Ergebnis der Namensauflösung.
- Eine einfache `GET`-Anfrage: keine Weiterleitungen, keine Cookies, kein Proxy, keine eigenen Header; nur die
  Statuszeile der Antwort wird gelesen. Weder Antwort noch Adresse erreichen Bus, Browser oder Log.
- **`verify_tls` steht standardmäßig auf `false`** (wie bei der alten Prüfung): Selbst signierte Zertifikate interner
  Server sind der Normalfall. Schalte es pro Ziel ein, wo du ein vertrauenswürdiges Zertifikat hast.

## Stand und Grenzen

- **Geprüft:** die automatischen Tests gegen lokale Gegenstellen (Server auf `127.0.0.1`, ein Test-Resolver) und die
  Prüf-Suite des Hosts; in einem echten Lyndrix-Core 1.13 mit MariaDB, mit einer Instanz und mit zwei Instanzen
  hinter einem Verteiler: Routen und Rechte, Stream, Prüfen nur auf Bedarf, Wechsel erreichbar/nicht erreichbar,
  Ziele über beide Instanzen, nichts von Adresse oder Antwort in Stream, Antworten oder Log.
- **Nicht geprüft:** Ziele mit TLS und eigener Zertifizierungsstelle am echten Core, IPv6-Ziele, die Obergrenze von
  200 Zielen am echten Core. Was im Einzelnen auf Annahmen beruht, steht in
  [Entwicklung](docs/entwicklung.md#was-nicht-geprüft-ist).
- **Gut zu wissen:** Jede Core-Instanz mit offenem Dashboard prüft für sich – ein Ziel bekommt also je Instanz eine
  Anfrage pro Intervall, nicht je Betrachter.

## Lizenz

Apache-2.0, siehe `LICENSE`.
