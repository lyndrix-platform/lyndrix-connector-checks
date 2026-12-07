# Changelog

Alle nennenswerten Änderungen an diesem Plugin. Das Format folgt
[Keep a Changelog](https://keepachangelog.com/de/1.1.0/); die Version entspricht der `version` im Manifest.

## [Unreleased]

## [0.1.0] - 2026-12-07

Erste veröffentlichte Version. Braucht Extended Dashboards ab 0.2.0 und Lyndrix-Core ab 1.13.0.

### Hinzugefügt
- Konnektor `checks` für Extended Dashboards: `hello` mit Domain `binary_sensor` und Fähigkeit `state`, ohne
  `account_schema` (genau ein gemeinsamer Zugang `default`); `accounts`, `status`, `state`, `query_result`,
  `call_result`, `bye` nach dem Bus-Vertrag des Hosts.
- Ziele im Konnektor: Tabelle und Routen `GET /targets`, `PUT /targets/{id}`, `DELETE /targets/{id}`,
  `POST /targets/test`; Schreiben nur mit dem Recht `targets.manage`, höchstens 200 Ziele, Fehlerkörper
  `{error: {code, message, field?}}`, Änderungen gehen als `checks:targets_changed` an die anderen Instanzen.
- Eine Entity `binary_sensor.<id>` je Ziel (`on`/`off`/`unknown`, `friendly_name`, `device_class`, `group`,
  `response_ms`, grober `detail`); `lc` ändert sich nur mit `s`.
- Prüfung nur auf Bedarf (`dash:want`), Intervall 10–3600 s (Standard 30) mit Streuung, höchstens 1–50 (Standard 10)
  parallel, Zeitgrenze 4 s; die Abfrage `states` prüft bei Bedarf einmal.
- Abruf mit Schutz: nur `http`/`https`, keine Zugangsdaten und kein Fragment, ein einfacher `GET` ohne Weiterleitungen,
  Cookies, Proxy und eigene Header, nur die Statuszeile wird gelesen; Link-Local- und unspezifizierte Adressen werden
  beim Speichern und vor jeder Prüfung auf Basis der aufgelösten Adresse abgelehnt.
- Einstellungen `interval_seconds` und `max_parallel`, Beschriftungen auf Englisch und Deutsch.
