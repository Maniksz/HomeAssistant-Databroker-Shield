# Installation in Home Assistant

Diese Schritte macht ein Mensch; die App installiert sich nicht selbst. Sie setzen eine Home-Assistant-OS-Installation (`amd64`) und Zugriff auf deren Freigabe `local_apps` voraus, über die App **Samba share** oder **Advanced SSH & Web Terminal**.

## 1. Saubere Kopie erzeugen

Nicht den Arbeitsordner kopieren: Er enthält eine virtuelle Umgebung (`.venv`, rund 58 MB) und `mutants/`. Stattdessen aus dem Repository-Wurzelordner ein sauberes Archiv des App-Ordners erzeugen:

```sh
git archive --format=tar.gz --prefix=databroker_shield/ -o databroker_shield.tar.gz HEAD:databroker_shield
```

Das Archiv enthält nur, was eingecheckt ist. Es ausgepackt in die Freigabe `local_apps` legen, sodass dort `local_apps/databroker_shield/config.yaml` liegt. Ältere Installationen nennen die Freigabe noch `addons`.

## 2. App installieren

1. **Einstellungen > Apps > App installieren** öffnen.
2. Oben rechts im Menü **Nach Updates suchen** wählen, damit Home Assistant den neuen Ordner findet.
3. Unter **Lokale Apps** erscheint **Databroker Shield**. Öffnen und **Installieren** wählen. Home Assistant baut das Image dabei aus dem `Dockerfile`; das dauert einige Minuten.

## 3. Optionen eintragen

Im Tab **Konfiguration**:

- `mailbox_host`: `imap.gmail.com`
- `mailbox_user`: die Mailadresse des Arbeitspostfachs
- `mailbox_password`: das Gmail-App-Passwort, **ohne Leerzeichen**
- `interval_hours`, `upstream_repo`, `upstream_ref` und `mailbox_port` auf den Vorgaben lassen.
- `notify_entity` zunächst leer lassen; Schritt 7 trägt sie ein.

Speichern. Was jede Option bedeutet, steht im Tab **Dokumentation** der App.

## 4. Starten und prüfen

1. Im Tab **Info** auf **Starten** klicken.
2. Im Tab **Log** erscheint nach kurzer Zeit der erste Statusblock: `Cycle started …`, `Sync: applied from github:…`, die Zählzeilen, `Scan: done` mit den Zeilen `main: …` und `junk: …`, gefundene Nachweise und `Next cycle: …`.
3. Im Tab **Info** zeigt die Sicherheitsstufe **8**.

Steht im Log eine Zeile `error: …` und ist die App gestoppt, erklärt der Tab **Dokumentation** die Meldung. Meist ist eine Option falsch.

## 5. Seite in der Seitenleiste einschalten und prüfen

Ab Version 0.2.0 hat die App eine eigene Seite in der Seitenleiste. Nach der Installation oder nach dem Update auf 0.2.0 (Schritt 6) einmal durchgehen:

1. Im Tab **Info** den Schalter **In Seitenleiste anzeigen** einschalten. In der Seitenleiste erscheint **Databroker Shield** mit einem Schild-Symbol.
2. Die Seite öffnen. Sie zeigt **Personen** mit `Noch keine Person angelegt.` und das Formular **Person hinzufügen**.
3. Oben auf **Postfach** wechseln und **Verbindung testen** wählen. Mit dem Gmail-Postfach erscheint `Verbindung erfolgreich. Gefundene Ordner: Hauptordner, Spam-Ordner.` Jedes andere Ergebnis erklärt der Tab **Dokumentation** im Abschnitt „Verbindungstest“. Nach `Anmeldung vom Mailserver abgelehnt.` läuft bis zum Neustart der App kein weiterer Test: App-Passwort im Tab **Konfiguration** prüfen, speichern, die App neu starten und erneut testen.
4. Sichtbarkeit mit zwei Nutzern prüfen:
   1. Unter **Einstellungen > Personen** einen zweiten Nutzer anlegen, der sich anmelden darf und **kein** Administrator ist, falls es noch keinen gibt.
   2. Als eigener Nutzer eine erfundene Person anlegen, etwa „Erika Muster“ mit `erika@example.org`. Die Adresse erscheint als `unbestätigt – noch nicht geschützt`.
   3. In einem anderen Browser oder einem privaten Fenster als zweiter Nutzer anmelden und die Seite öffnen. Die Seite erscheint auch ihm in der Seitenleiste, die Liste ist leer. Eine weitere erfundene Person anlegen, etwa „Max Muster“ mit `max@example.org`.
   4. Jeder der beiden Nutzer sieht auf der Seite nur seine eigene Person. Ab Version 0.3.0 haben beide Personen zusätzlich einen Sensor, den beide Nutzer sehen; das ist so gewollt. Danach beide Personen über **Person löschen** wieder entfernen.
5. Im Tab **Info** zeigt die Sicherheitsstufe weiterhin **8**; die +2 kommen jetzt von Ingress.

Erscheint die Seite nicht oder zeigt sie nur eine Fehlermeldung, während der Log weiter Statusblöcke schreibt, oder stoppt die App mit `error: the panel cannot listen on 0.0.0.0:8099: …`, kann AppArmor die Seite blockieren: siehe [Wenn AppArmor etwas blockiert](#wenn-apparmor-etwas-blockiert).

## 6. Nach einem Update neu bauen

Nach neuem Code wieder eine saubere Kopie erzeugen (Schritt 1), den Ordner in `local_apps` ersetzen und in der App **Neu bauen** wählen. Über SSH geht das auch mit:

```sh
ha apps rebuild --force local_databroker_shield
```

Steigt die Version in `config.yaml`, bietet Home Assistant stattdessen ein Update an, etwa von 0.2.0 auf 0.3.0; dann **Nach Updates suchen** (Schritt 2) und das Update installieren. Nach dem Update auf 0.2.0 Schritt 5 durchgehen, nach dem Update auf 0.3.0 Schritt 7.

## 7. Sensoren, Benachrichtigung und Entwürfe prüfen

Ab Version 0.3.0 zeigt die App Sensoren in Home Assistant, meldet neue Funde ans Telefon und legt auf der Seite Antrags-Entwürfe an. Was die Sensoren bedeuten, steht im Tab **Dokumentation** der App. Nach der Installation oder dem Update einmal durchgehen:

1. **Neu bauen und Sicherheitsstufe:** bei einem Update die saubere Kopie (Schritt 1) in `local_apps` legen und das Update auf 0.3.0 installieren oder die App neu bauen (Schritt 6). Im Tab **Info** zeigt die Sicherheitsstufe weiterhin **8**. Die App hat jetzt `homeassistant_api`; das gibt ihr Administrator-Zugriff auf Home Assistant, senkt die Stufe aber nicht. Startet die App gar nicht, die Zeile im Tab **Log** notieren und melden.
2. **Sensoren im Dashboard:** Nach dem Start erscheinen `sensor.databroker_shield_work_mailbox` („Arbeits-Postfach: Broker mit Nachweis“) und pro Person ein Sensor `sensor.databroker_shield_person_…` („<Name>: zutreffende Broker“). Den Sensor des Arbeitspostfachs und einen Personen-Sensor mit den Kachel-Karten aus dem Tab **Dokumentation** (Abschnitt „Sensoren im Dashboard“) in ein Dashboard legen. Der Sensor des Arbeitspostfachs zeigt `unknown`, bis der erste Scan nach dem Start fertig ist, danach eine Zahl, und die Kachel darunter `done` und die Zeit des Zyklus.
3. **Entwürfe:** auf der Seite eine erfundene Person anlegen, etwa „Erika Muster“ mit `erika@example.org`, und die Region `eu` wählen. Ihr Sensor zeigt nach wenigen Sekunden eine Zahl größer 0 und `drafts` 0. Unter **Antrags-Entwürfe** auf **Entwürfe anlegen** drücken; oben steht `Entwürfe angelegt; nichts wurde gesendet.`, und nach wenigen Sekunden steigt `drafts` auf der Kachel auf denselben Wert wie der Zustand. Ein zweiter Druck ändert nichts. Danach die Person wieder löschen; ihr Sensor verschwindet nach wenigen Sekunden.
4. **Falsche Notify-Entität:** im Tab **Konfiguration** `notify_entity` auf eine Entität setzen, die es nicht gibt, etwa `notify.gibt_es_nicht`, speichern und die App neu starten. Die Benachrichtigung braucht einen neuen Fund: Erst wenn ein Zyklus Post von einem Broker findet, der noch nie gemeldet wurde, steht im Log `ha: notify entity not found or unavailable; notifications wait`. Nachweise von vor dem Update meldet die App nie, deshalb kann das dauern. Die Meldung geht dabei nicht verloren.
5. **Benachrichtigung aufs Telefon:** die Notify-Entität des Telefons finden, wie im Tab **Dokumentation** unter „Benachrichtigungen“ beschrieben, in `notify_entity` eintragen, speichern und die App neu starten. Der Neustart führt einen Zyklus aus; danach kommt auf dem Telefon die wartende Benachrichtigung mit dem Titel `Databroker Shield`, etwa „Arbeits-Postfach: 1 neuer Broker“. Sie kommt nur einmal, auch nach einem weiteren Neustart der App nicht wieder. Wer den vorigen Punkt auslässt, sieht die erste Benachrichtigung nach dem ersten Zyklus mit neuer Broker-Post.
6. **Neustart von Home Assistant:** unter **Einstellungen > System** Home Assistant neu starten. Die Sensoren sind kurz weg und spätestens eine Minute, nachdem Home Assistant wieder antwortet, wieder da. Im Log können dabei `ha: Home Assistant does not answer (…); sensors follow when it does` und `ha: Home Assistant answers again` stehen; fehlen sie, war Home Assistant schneller zurück, als die App nachsah.
7. **Optional, Knopf im Dashboard:** eine Schaltflächen-Karte anlegen, die die Seite öffnet, wie im Tab **Dokumentation** unter „Die Seite vom Dashboard aus öffnen“ beschrieben.

Erscheinen keine Sensoren, steht im Log `ha: Home Assistant does not answer (unavailable); sensors follow when it does` und folgt kein `ha: Home Assistant answers again`, kann AppArmor die Verbindung zum Supervisor (`supervisor`) blockieren: siehe [Wenn AppArmor etwas blockiert](#wenn-apparmor-etwas-blockiert).

## Wenn AppArmor etwas blockiert

Docker auf dem Entwicklungsrechner läuft ohne AppArmor; das Profil `apparmor.txt` greift erst in Home Assistant. Startet die App dort nicht, scheitert ein Schritt mit einer Zugriffsmeldung, kommt die Seite in der Seitenleiste nicht (Schritt 5) oder erreicht die App Home Assistant nicht, weil die Verbindung zu `supervisor` verweigert wird (Schritt 7):

1. Das Profil in den Beschwerde-Modus schalten: in `local_apps/databroker_shield/apparmor.txt` die Zeile `profile databroker_shield flags=(attach_disconnected,mediate_deleted) {` zu `profile databroker_shield flags=(attach_disconnected,mediate_deleted,complain) {` ändern und ebenso die Zeile `profile python …` um `,complain` ergänzen. Dann die App neu bauen und starten.
2. Im Beschwerde-Modus läuft alles, AppArmor schreibt nur mit, was es verboten hätte. Diese Zeilen auf dem Host lesen:

   ```sh
   journalctl _TRANSPORT="audit" -g 'apparmor="ALLOWED"'
   ```

3. Die gemeldeten Zeilen weitergeben, damit das Profil ergänzt wird. Danach `,complain` wieder entfernen und neu bauen.

Notlösung, bis das Profil passt: `apparmor.txt` aus dem Ordner in `local_apps` löschen und neu bauen. Die App läuft dann mit dem Standardprofil von Home Assistant, die Sicherheitsstufe sinkt auf 7.

## Vor einer Veröffentlichung

Bevor andere das Repository als App-Repository hinzufügen, fehlen noch eine Lizenz und eine Maintainer-Zeile in `repository.yaml`. Beides entscheidet der Besitzer des Repositorys.
