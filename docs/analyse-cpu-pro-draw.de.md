# Analyse: CPU-Kosten pro Draw (Vice City, RX 9070 und Ryzen 5 5600X)

Stand: 14.12.2026. Grundlage sind zwei `launcher.log` mit VODKA 0.7.0
(Build `ad61e45734ef`) und 0.7.1 (Build `0585b4086b34`) bei 2560x1440 mit
FSR, ausgewertet mit `scripts/hitch_report.py`, sowie der Quelltext dieses
Stands. Codeänderungen enthält dieses Dokument nicht. Es sammelt, was die
Logs belegen, wo im Code die Arbeit pro Draw anfällt, und was erst ein
Tracy-Profil klären kann (Anleitung: `docs/tracy-profiling.de.md`).

## 1. Was die Logs belegen

**Die Frame-Zeit wächst linear mit der Zahl der Draws.** In allen Läufen mit
Spielwelt liefert die Anpassung von ms/frame an die Draws pro Frame (die
5-Sekunden-Zeilen von `larp_gpu::host`):

| Lauf (Auszug)          | ms/frame bei 0 Draws | pro 1000 Draws | r    |
|------------------------|----------------------|----------------|------|
| 0.7.0, FG an, 20 min   | 18,0                 | 1,98           | 0,73 |
| 0.7.0, FG aus, 5 min   | 17,8                 | 1,91           | 0,84 |
| 0.7.0, FG an, 7 h      | 20,4                 | 1,83           | 0,68 |
| 0.7.0, FG an, 44 min   | 20,9                 | 2,09           | 0,84 |
| 0.7.1, FG aus          | 22,5                 | 1,50           | 0,67 |

Bei 10.000 Draws sind das rund 38 bis 42 ms, also 24 bis 26 FPS. Die Stadt liegt
meist bei 6.000 bis 10.000 Draws, Spitzen bei über 20.000. Das passt zu
deinen 1%-Lows.

**Die GPU ist nicht die Grenze.** Series S gegen X, FSR-Stufe und FG an/aus
ändern die FPS kaum (deine Messungen). `gpu_wait_ms` ist in den Hitch-Zeilen
fast immer 0.

**Das Kompilieren von Pipelines ist nicht die Ursache.** `pso_wait_ms` ist
praktisch immer 0. Kompiliert wird nur während der Startpause, siehe
Abschnitt 4.

**Nur ein Teil der Zeit ist gemessen.** `prep` (die Zahl „ms preparing“)
wächst um 0,3 bis 0,9 ms pro 1000 Draws. Das ist weniger als die Hälfte der
1,5 bis 2,1 ms. Die übrigen etwa 1 bis 1,7 ms pro 1000 Draws stehen in keiner
Zahl, die VODKA heute loggt.

## 2. Was `prep` misst und was nicht

`prep` wird in `crates/larp-gpu/src/host.rs` gemessen: `HITCH_PRE_PREP` um
Zeile 11154 und `HITCH_PREP` um Zeile 11652. Gemessen wird die Zeit auf dem
übergebenden Thread, von der genommenen Sperre bis die Listen der Übergabe
vorbereitet sind (Speicherkopien, `shadow::preparing`, Schreibüberwachung).
Das Aufzeichnen der Draws selbst ist darin **nicht** enthalten.

Der Weg eines Draws mit dem Standard `LARP_DEFER_LISTS=1` (laut Log an,
`threads=6`, `priority="above_normal"`):

1. **Thread des Titels** (Render-Thread, bei dir 8 Stück): Der Titel ruft
   `draw` auf (`crates/larp-gpu/src/list.rs`, ca. Zeile 2427). Mit
   aufgeschobenen Listen schreibt der Aufruf nur seine Argumente in einen
   Wortstrom (`crates/larp-gpu/src/list/thin.rs`, Kopfkommentar). Arbeit,
   die nicht an einer Liste hängt, läuft dort, wo der Titel sie aufruft,
   zum Beispiel das Anlegen von Views (`descriptor.rs` ab Zeile 1731, Zone
   `views: the title creates a view`). Auf welchem Thread das Schützen von
   Speicherbereichen läuft (`watch.rs` ab Zeile 1738, Zonen `guards: …`),
   zeigt erst das Profil.
2. **Übersetzer** `larp-list-0` bis `larp-list-5`: Sie arbeiten den Strom
   ab. Pro Draw `bind` (`draw.rs` ca. Zeile 4547: Pipeline, Root-Views,
   Tabellen) und gegebenenfalls der Durchgang über die Buffer-Views des Heaps
   (`draw.rs` ca. Zeile 5117, einmal pro Liste).
3. **Übergabe**: Der übergebende Thread des Titels wartet, bis seine Listen
   übersetzt sind (`thin_wait`, `thin.rs` ca. Zeile 1171), und bereitet dann
   die Übergabe vor (`prep`).

`thin_wait` ist in normalen Frames ungefähr 0. Die Übersetzer kommen also
hinterher. Daraus folgt: Die nicht gemessenen 1 bis 1,7 ms pro 1000 Draws
liegen sehr wahrscheinlich **vor** der Übergabe, also beim Aufzeichnen auf
den Threads des Titels oder in deren Abstimmung untereinander. Laut
Kopfkommentar von `thin.rs` verteilt der übergebende Thread des Titels die
Arbeit einer Phase an die Render-Threads und wartet auf alle. Welcher Teil
davon Code des Titels ist und welcher VODKA, zeigen die Logs nicht. Das
muss das Profil klären.

## 3. Hypothesen, die das Profil prüfen soll

Keine davon ist belegt. Jede nennt, woran man sie im Profil erkennt.

**H1: Synchrone Arbeit auf den Threads des Titels.** Views anlegen,
Bereiche schützen, Tabellen notieren (`tablefill::noted`, `rootsize`). Im
Profil: Zonen `views: …`, `guards: …` und `mirror: …` auf den Render-Threads
des Titels, ihr Anteil am Frame, wachsend mit den Draws.

**H2: Zu viele Threads für 6 Kerne.** Gleichzeitig laufen 8 Render-Threads
des Titels, 6 Übersetzer mit Priorität über normal, 2 Pipeline-Worker im
Spiel und die übrigen Threads des Titels. Dafür spricht: 8 statt 6
Render-Threads haben nichts geändert, und die CPU-Last lag bei 84 %. Im
Profil: Kontextwechsel (nur als Administrator, siehe Anleitung), also Threads
des Titels, die bereit sind, aber keinen Kern bekommen, während die
Übersetzer laufen. Wenn sich das zeigt, wäre `LARP_THIN_THREADS=4` ein
günstiger Test. Er wirkt nur zur Laufzeit und baut keine Shader neu
(`pipeline/manifest.rs`, `RUNTIME_ONLY`).

**H3: Vorbereitung der Übergabe.** Das ist der gemessene Teil, 0,3 bis
0,9 ms pro 1000 Draws. Im Profil: `copy of title memory`, `write watch: …`
und `what shaders wrote: …` auf dem übergebenden Thread.

**H4: Kosten im Code des Titels selbst.** Die Engine von Vice City braucht
pro Draw auch eigene CPU-Zeit. Auf der Konsole ist diese Arbeit auf deren
CPU abgestimmt. Im Profil: Zeit auf den Render-Threads außerhalb aller
VODKA-Zonen. Wäre das der Hauptteil, ließe sich in VODKA wenig gewinnen.

## 4. Korrektur: die „Kompilier-Falle“ gibt es so nicht

Ich hatte vermutet, dass nach dem Update auf 0.7.1 im Spiel mit nur 2
Workern kompiliert wurde (`in_world_worker_cap`,
`crates/larp-gpu/src/pipeline/make.rs` ca. Zeile 2525). Die Logs widerlegen
das:

- `host pipeline workers: started workers=8 while_held=8`: Gestartet wurde
  mit 8 Workern, und der Titel wurde festgehalten.
- Während des ganzen Kompilierens lief das Spiel mit 1 bis 10 Draws und
  60 FPS, also im Ladebildschirm. Die Spielwelt (Tausende Draws) begann
  erst, als der Rückstau bei 0 war (`pipelines: startup queue drained`).
- Im ersten Lauf nach dem Update sank der Rückstau von 11:39 bis 11:50 nur
  um etwa 1.600 Pipelines, danach in 2 Minuten um 58.000. Insgesamt waren es
  60.619 Pipelines in 15 Minuten, ähnlich wie deine 97.000 in 20 Minuten bei
  der Neuinstallation. Warum der Anfang so langsam war, zeigt das Log
  nicht.

Eine Änderung an der Grenze für das Kompilieren im Spiel hätte also nichts
bewirkt. Ich habe sie deshalb nicht umgesetzt. Wer im Spiel dennoch mehr
Worker will, kann schon heute `LARP_IN_WORLD_PIPELINE_WORKERS` setzen.

## 5. Ein Hänger von rund 900 ms beim Betreten der Welt

In fast jedem Lauf gibt es einen Frame von 860 bis 1.120 ms. In einem Fall
waren es 2.116 ms. Es ist jedes Mal der **erste Frame der Spielwelt**: Die
5-Sekunden-Zeile davor zeigt den Ladebildschirm (8 bis 20 Draws, 60 FPS),
der Hänger selbst hat schon 4.000 bis 23.000 Draws. Danach kommt er nicht
wieder. Das deckt sich mit deiner Beobachtung („in den ersten Sekunden, dann
verschwinden sie“). `thin_wait_ms` ist darin mit 640 bis 880 ms der größte
Posten, `pso_wait_ms` ist 0: Der erste Frame der Welt wartet fast eine
Sekunde auf die Übersetzung seiner Listen. Wahrscheinlich wird dabei vieles
zum ersten Mal angelegt (Views, Host-Ressourcen). Belegt ist das nicht.

Für die Messung heißt das: Ein Benchmark, der den Einstieg mitzählt, hat
dadurch schlechtere 0,1%-Lows, ohne dass es im Spiel weiter ruckelt.
Messungen erst ein paar Sekunden nach dem Laden starten.
`scripts/hitch_report.py` führt diese Hitches deshalb getrennt
(„entering the world“). Ohne sie ist der längste Hitch im Spiel in deinen
Läufen 80 bis 260 ms lang statt rund 900 ms.

Ob sich der Einstieg verkürzen lässt, kann `LARP_THIN_TRACE_MS=200` zeigen.
Es wirkt nur zur Laufzeit (`RUNTIME_ONLY`) und loggt für Übergaben über
200 ms, wie lange die letzte Liste wartete, wie lange ihre Übersetzung
dauerte und welcher Teil ungedeckt blieb
(`crates/larp-gpu/src/list/thin/trace.rs`). Weil der Hänger nur einmal beim
Laden auftritt, ist das ein Komfortthema und hat für die Frame-Zeiten im
Spiel keine Priorität.

## 6. Was in diesem Branch geändert ist

- `scripts/hitch_report.py`: die Auswertung oben, für jedes `launcher.log`.
- Log-Zeilen beim ersten Lesen von `LARP_TEXTURE_AT_CACHE` und
  `LARP_RECORD_PRIORITY`, damit ein Log zeigt, ob sie an waren.
- Der Trimmer für den Shader-Cache des Treibers startet nur noch auf NVIDIA
  oder wenn `LARP_DRIVER_CACHE_TRIM` gesetzt ist. Er sucht ausschließlich
  NVIDIAs DXCache. Auf der RX 9070 kostete jede seiner 5 Suchen 25 bis
  190 ms auf einem Idle-Thread und fand nichts. Der Gewinn ist klein.
- `docs/tracy-profiling.de.md`: Bauen und Aufnehmen eines Tracy-Profils.

Optimierungen am Pfad pro Draw sind bewusst nicht dabei. Ohne Profil wäre
jede davon geraten.

## 7. Nachtrag: VODKA 0.7.2 und 0.7.3

Beide Versionen sind in diesen Branch gemergt. 0.7.3 ändert zwei Dinge,
die Hypothese H2 (zu viele Threads für 6 Kerne) direkt betreffen:

- Die Übersetzer-Threads erben ihre Priorität jetzt nach Bedarf
  (`PriorityMode::Demand`), statt die Threads des Titels mit erhöhter
  Priorität zu verdrängen.
- Ohne gesetztes `LARP_SUBRENDER_WORKERS` richtet sich die Zahl der
  Render-Threads nach der CPU: 6 bei 12 logischen Prozessoren
  (`apps/larp/src/subrender.rs`, `default_workers`).

Der Launcher setzt `LARP_SUBRENDER_WORKERS` aber bei jedem Start aus
seiner Einstellung „Render-Threads“
(`launcher/src-tauri/src/process/environment.rs`, Standard 8 in
`config.rs`), und ein gesetzter Wert hat Vorrang. Über den Launcher
gestartet greift die neue Vorgabe deshalb nie. Auf dem 5600X muss man
„Render-Threads“ von Hand auf 6 stellen, um zu bekommen, was 0.7.3 für
diese CPU vorsieht. Unter 0.7.0 brachte 6 statt 8 keinen messbaren
Unterschied. Mit der neuen Priorität der Übersetzer ist das neu zu messen.

### Messung: 6 gegen 8 Render-Threads unter 0.7.3 (14.12.2026)

Gleiche Einstellungen, FG 2x, beide Läufe ohne Kompilieren im Spiel:

| Draws  | 8 Threads (55 min) | 6 Threads (5 min) |
|--------|--------------------|-------------------|
| 6–8k   | 35,5 ms            | 39,4 ms           |
| 8–10k  | 36,3 ms            | 40,6 ms           |
| >10k   | 38,6 ms            | 41,9 ms           |

Mit 6 Threads ist jeder Bereich etwa 3 bis 4 ms pro Frame langsamer. Es
gab 12 statt 3,9 Hitches pro Minute, und der Spieler maß 23–29 FPS mit
14/11 statt 24–35 mit 19/17. Der Lauf mit 6 Threads ist kurz (26
Abschnitte zu 5 s), die Richtung ist aber in allen Bereichen gleich. Auf
dem Ryzen 5 5600X bleibt „Render-Threads“ deshalb auf 8. Die Vorgabe von
0.7.3 (6 auf 12 logischen Prozessoren) wäre hier ein Rückschritt.
Hypothese H2 ist damit für die Render-Threads des Titels widerlegt: Mehr
Threads helfen, obwohl die CPU nur 6 Kerne hat.
