# Tracy-Profil aufnehmen (Windows)

Diese Anleitung beschreibt, wie man VODKA mit dem Tracy-Profiler baut und
ein Profil aus einer belebten Szene aufnimmt. Das Profil zeigt, auf welchen
Threads die CPU-Zeit pro Frame tatsächlich liegt. Die Logs zeigen das nicht:
Die Wartezeiten in einer Hitch-Zeile überlappen sich, und in den Messungen
für Vice City (RX 9070, Ryzen 5 5600X) erklären die gemessenen Zeiten nur
einen Teil der Frame-Zeit. Der Rest wächst mit der Zahl der Draws, um etwa
1,8 bis 2 ms pro 1000 Draws (`scripts/hitch_report.py` gibt diese Werte für
jeden Lauf aus).

Die Tracy-Unterstützung ist schon im Code: das Crate `crates/larp-tracy`,
das Feature `tracy` in `apps/larp/Cargo.toml` und das Profil
`[profile.tracy]` in `Cargo.toml`. Ein normaler Release-Build enthält davon
nichts.

## 1. Werkzeuge installieren (einmalig)

Benötigt werden die Werkzeuge aus dem Abschnitt „Build from source“ der
`README.md`, für die Laufzeit allein:

- **Rust über rustup** (<https://rustup.rs>). Die Toolchain-Version steht in
  `rust-toolchain.toml` und wird beim ersten Build automatisch installiert.
- **Visual Studio Build Tools** mit der Workload „Desktopentwicklung mit
  C++“ und einem **Windows SDK**. Das SDK bringt auch `dxc.exe` mit;
  `apps/larp/build.rs` sucht es selbst in den Windows Kits. Ein anderes
  `dxc.exe` kann man mit der Umgebungsvariable `DXC` angeben.
- **Git** (<https://git-scm.com>).
- **Tracy 0.14.1**, genau diese Version, weil der Client im Spiel dieses
  Protokoll spricht (`crates/larp-tracy/Cargo.toml`). Die Windows-ZIP gibt
  es unter <https://github.com/wolfpld/tracy/releases/tag/v0.14.1>. Daraus
  wird `tracy-profiler.exe` gebraucht.

Node.js, pnpm und NSIS braucht man nur für den Launcher und das
Installationsprogramm, hier also nicht.

## 2. Bauen

In PowerShell:

```powershell
git clone https://github.com/lemajinn6967/Nordhaeuser-Doppelkorn.git
cd Nordhaeuser-Doppelkorn
git checkout claude/dreamy-dirac-vlhoio   # oder den Branch, der profiliert werden soll

$env:RUSTFLAGS = '-C target-cpu=x86-64-v3'   # wie der Release-Build (scripts/build-release.ps1)
cargo build --locked --profile tracy -p larp --features tracy
```

Der erste Build dauert lange: Release-Codegenerierung mit Fat-LTO. Das
Ergebnis liegt unter `target\tracy\vodka.exe`.

## 3. Den Build einsetzen

Der Launcher startet `vodka.exe` aus seinem eigenen Ordner, bei dir
`C:\Users\danis\AppData\Local\VODKA\vodka.exe`. Der Ordner
`shader-replace` muss neben `vodka.exe` liegen bleiben (`README.md`).

```powershell
$vodka = 'C:\Users\danis\AppData\Local\VODKA'
Copy-Item "$vodka\vodka.exe" "$vodka\vodka.release.exe"     # Sicherung
Copy-Item .\target\tracy\vodka.exe "$vodka\vodka.exe"
```

Zurück zum Release-Build:

```powershell
Copy-Item "$vodka\vodka.release.exe" "$vodka\vodka.exe"
```

Zum Shader-Cache: Die Übersetzungen der Shader werden nach dem Quelltext des
Übersetzers gespeichert, nicht nach der `vodka.exe`
(`crates/larp-gpu/src/shader_cache.rs`, `build()`). Die Pipeline-Blobs
werden nach der Beschreibung der Host-Pipeline benannt. Ein Build vom selben
Stand wie das installierte 0.7.1 findet deshalb die vorhandenen
Übersetzungen und Blobs. Neu angelegt wird nur das „warm manifest“, denn es
hängt an der `vodka.exe` (`crates/larp-gpu/src/pipeline/manifest.rs`).
Der erste Start mit dem neuen Build kann deshalb länger dauern als sonst.
Wie lange, ist nicht gemessen.

## 4. Aufnehmen

1. `tracy-profiler.exe` starten. Es wartet auf eine Verbindung zu
   `127.0.0.1`.
2. Den Launcher mit der Variable für die feinen Zonen starten. Der Launcher
   reicht `LARP_*`-Variablen, die er nicht selbst verwaltet, an das Spiel
   weiter:

   ```powershell
   $env:LARP_TRACY_FINE = '1'
   & 'C:\Users\danis\AppData\Local\VODKA\vodka-launcher.exe'
   ```

   PowerShell **als Administrator** öffnen: Nur dann kann Tracy unter
   Windows die Kontextwechsel aufzeichnen, also sehen, wann ein Thread
   keinen Kern bekommt. Gerade das ist auf 6 Kernen und 12 Threads wichtig.

   `LARP_TRACY_FINE=1` schaltet die Zonen in den Pfaden ein, die tausendmal
   pro Frame laufen: `list: draw`, `draw: bind (pipeline, roots, tables)`,
   `list: root view`, `views: …`, `mirror: …` (`zone_fine!` im Code). Genau
   diese Pfade wachsen mit der Zahl der Draws. Ohne die Variable fehlen sie
   im Profil.
3. Im Spiel an eine Stelle gehen, die sicher ruckelt (viele Draws;
   bei dir zum Beispiel Autofahrt durch die Stadt). Frame-Generation aus,
   damit sie das Bild nicht mitbestimmt.
4. Im Profiler auf „Connect“ klicken, etwa **30 Sekunden** aufnehmen, dann
   „Stop“. Länger ist nicht nötig, und mit feinen Zonen wird die Datei sehr
   groß.
5. Speichern (Disk-Symbol), zum Beispiel als `vc-stadt.tracy`.

Mit Tracy läuft das Spiel langsamer, mit feinen Zonen deutlich. Die
absoluten FPS im Profil sind deshalb nicht vergleichbar mit normalen Läufen.
Aussagekräftig sind die Anteile: welcher Thread wie viel eines Frames
belegt und welche Zone darin am meisten Zeit hat.

## 5. Was im Profil anzuschauen ist

- **Frame-Marken**: die Presents des Titels. Einen langen Frame und einen
  normalen nebeneinanderlegen.
- **Statistik (Statistics, nach Gesamtzeit sortiert)**: Welche Zonen tragen
  am meisten? Besonders `list: draw`, `draw: bind (pipeline, roots, tables)`,
  `draw: heap buffer views pass`, `list: root view`, `mirror: …`,
  `write watch: …` und `copy of title memory`.
- **Threads**: die Aufnahme-Threads des Titels (die „Render-Threads“ aus dem
  Launcher, bei dir 8), die Übersetzer-Threads `larp-list-0` bis
  `larp-list-5` (`crates/larp-gpu/src/list/thin.rs`) und `larp-pipelines-*`
  für Pipelines. Wer ist im langen Frame durchgehend beschäftigt, und wer
  wartet?

Wer das Profil weitergeben will: Die `.tracy`-Datei lässt sich mit
`tracy-csvexport` (aus demselben Tracy-Release) in eine CSV-Tabelle der
Zonen umwandeln, die sich ohne Tracy lesen lässt.
