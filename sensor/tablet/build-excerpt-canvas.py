import json
from pathlib import Path

src = Path(r"c:\Users\Leon\Downloads\doublecut\sensor\tablet\excerpt-window.json")
rows = json.loads(src.read_text(encoding="utf-8"))

def label(row, index):
    t = row["t"]
    if index == 0 or t.endswith(".000") or t[6:8] != rows[index - 1]["t"][6:8]:
        return t[:8]
    if row["t"] == "20:55:10.695":
        return "10.695"
    return ""

categories = [label(row, i) for i, row in enumerate(rows)]
mm_plot = [950 if row["mm"] >= 8000 else row["mm"] for row in rows]
plug_plot = [900 if row["plug"] == "True" else 0 for row in rows]

zoom = [row for row in rows if "20:55:09.800" <= row["t"] <= "20:55:11.200"]
zoom_categories = []
for i, row in enumerate(zoom):
    if i == 0 or row["t"][6:8] != zoom[i - 1]["t"][6:8] or row["t"] in ("20:55:10.647", "20:55:10.695", "20:55:10.770"):
        zoom_categories.append(row["t"][3:])
    else:
        zoom_categories.append("")
zoom_mm = [220 if row["mm"] >= 8000 else row["mm"] for row in zoom]

table_rows = []
table_tones = []
for row in rows:
    mm = row["mm"]
    shown = "außer Reichweite" if mm >= 8000 else str(mm)
    window = "ja" if 5 <= mm <= 45 else "nein"
    plug = "an" if row["plug"] == "True" else "aus"
    table_rows.append([row["t"], shown, window, plug])
    if row["t"] == "20:55:10.695":
        table_tones.append("warning")
    elif 5 <= mm <= 45:
        table_tones.append("info")
    else:
        table_tones.append(None)

def js(value):
    return json.dumps(value, ensure_ascii=False)

canvas = f"""import {{ Callout, CollapsibleSection, H1, H2, LineChart, Row, Stack, Stat, Table, Text }} from "cursor/canvas";

const categories = {js(categories)};
const mmPlot = {js(mm_plot)};
const plugPlot = {js(plug_plot)};
const zoomCategories = {js(zoom_categories)};
const zoomMm = {js(zoom_mm)};
const tableRows = {js(table_rows)};
const tableTones = {js(table_tones)};

export default function SensorSchaltenAusschnitt() {{
  return (
    <Stack gap={{20}}>
      <H1>Schalten um 20:55:10.770</H1>
      <Text tone="secondary">
        Ausschnitt aus sensor.log, 20:55:05.770 bis 20:55:15.767, 419 Messwerte über USB.
        Haltezeit 50 ms, Grenze 45 mm. Quelle: Tablet, 29.12.2026.
      </Text>

      <Row gap={{16}}>
        <Stat value="20:55:10.770" label="Steckdose an bei 15 mm" tone="warning" />
        <Stat value="7, 30, 15" label="Werte direkt vor dem Schalten" />
        <Stat value="64" label="Werte von 5 bis 45 mm im Ausschnitt" />
      </Row>

      <Stack gap={{8}}>
        <H2>Abstand von 5 Sekunden vor bis 5 Sekunden nach dem Schalten</H2>
        <LineChart
          categories={{categories}}
          series={{[
            {{ name: "Abstand mm", data: mmPlot, tone: "info" }},
            {{ name: "Steckdose an", data: plugPlot, tone: "warning" }},
          ]}}
          height={{280}}
          yMin={{0}}
          yMax={{950}}
          valueSuffix=" mm"
          referenceLines={{[{{ value: 45, label: "Grenze 45 mm", tone: "danger" }}]}}
        />
        <Text tone="secondary" size="small">
          Waagerecht: Uhrzeit. Senkrecht: Abstand in mm. 8190 mm heißt außer Reichweite und ist hier bei 950 mm gezeichnet.
          Die Linie Steckdose an liegt bei 900, solange die Dose an ist, sonst bei 0.
        </Text>
      </Stack>

      <Stack gap={{8}}>
        <H2>Nahaufnahme um das Schalten</H2>
        <LineChart
          categories={{zoomCategories}}
          series={{[{{ name: "Abstand mm", data: zoomMm, tone: "info" }}]}}
          height={{240}}
          yMin={{0}}
          yMax={{220}}
          valueSuffix=" mm"
          referenceLines={{[{{ value: 45, label: "Grenze 45 mm", tone: "danger" }}]}}
        />
        <Text tone="secondary" size="small">
          Waagerecht: Uhrzeit von 20:55:09.811 bis 20:55:11.198. Senkrecht: Abstand in mm.
          Werte über 220 mm und außer Reichweite sind bei 220 mm gezeichnet.
          Um 20:55:10.647, 20:55:10.671 und 20:55:10.695 kamen 7, 30 und 15 mm.
        </Text>
      </Stack>

      <Callout tone="warning" title="Drei Werte im Fenster, dann ging die Dose an">
        Bis 20:55:08 lag der Abstand bei etwa 550 bis 900 mm. Ab 20:55:09 sprang er wild.
        Um 20:55:10.647 begann der Lauf 7, 30, 15 mm. Die Haltezeit zählt ab dem ersten Wert im Fenster.
        Im Log steht das fertige Einschalten um 20:55:10.770 bei 15 mm. Danach blieb die Dose an,
        obwohl weiter 0 mm, außer Reichweite und Werte über 45 mm kamen.
      </Callout>

      <CollapsibleSection title="Alle 419 Messwerte im Ausschnitt" count={{419}} defaultOpen>
        <Table
          headers={{["Uhrzeit", "Abstand mm", "Im Fenster 5 bis 45", "Steckdose"]}}
          rows={{tableRows}}
          rowTone={{tableTones}}
          columnAlign={{["left", "right", "left", "left"]}}
          striped
          stickyHeader
        />
      </CollapsibleSection>
    </Stack>
  );
}}
"""

out = Path(r"C:\Users\Leon\.cursor\projects\c-Users-Leon-Downloads-doublecut\canvases\sensor-schalten-ausschnitt.canvas.tsx")
out.write_text(canvas, encoding="utf-8")
print("wrote", out, "chars", len(canvas))
