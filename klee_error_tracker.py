#!/usr/bin/env python3

import json
import re
import sys
import webbrowser
from pathlib import Path

def parse_info(klee_dir):
    f = klee_dir / "info"
    if not f.exists():
        return {}

    t = f.read_text(errors="replace")

    def gi(pat):
        m = re.search(pat, t)
        if m:
            return int(m.group(1))
        else:
            return 0

    def gs(pat):
        m = re.search(pat, t)
        if m:
            return m.group(1).strip()
        else:
            return "?"

    if t:
        cmd = t.splitlines()[0]
    else:
        cmd = "?"

    return {
        "paths": gi(r"explored paths = (\d+)"),
        "done": gi(r"completed paths = (\d+)"),
        "tests": gi(r"generated tests = (\d+)"),
        "instrs": gi(r"total instructions = (\d+)"),
        "queries": gi(r"total queries = (\d+)"),
        "started": gs(r"Started: (.+)"),
        "elapsed": gs(r"Elapsed: (.+)"),
        "cmd": cmd,
    }

def parse_errors(klee_dir):
    # map klee's weird names to stuff that makes sense
    type_map = {
        "div": "div_by_zero",
        "assert": "assert_fail",
        "ptr": "mem_fault",
        "free": "mem_fault"
    }

    errors = []

    # look for all the .err files klee spit out
    for f in sorted(klee_dir.glob("*.err")):
        t = f.read_text(errors="replace")

        if t.strip():
            msg = t.splitlines()[0]
        else:
            msg = "unknown"

        parts = f.stem.split(".")
        if len(parts) > 1:
            raw_type = parts[-1]
        else:
            raw_type = "err"

        etype = type_map.get(raw_type, raw_type)
        loc = "unknown"
        source_line = None

        # try to find where it died in the actual C code
        for m in re.finditer(r"[\w./]+\.c(?:pp)?:\d+", t):
            if "klee_src" not in m.group(0):
                loc = m.group(0)
                break

        if loc != "unknown":
            try:
                src_file, lineno = loc.rsplit(":", 1)
                lineno = int(lineno)
                src_path = Path(src_file)
                if not src_path.is_absolute():
                    src_path = klee_dir.parent / src_path
                lines = src_path.read_text(errors="replace").splitlines()
                if 1 <= lineno <= len(lines):
                    source_line = lines[lineno - 1].strip()
            except Exception:
                pass

        if etype in ("mem_fault", "div_by_zero"):
            sev = "high"
        else:
            sev = "medium"

        errors.append({
            "file": f.name,
            "test_id": f.stem,
            "type": etype,
            "loc": loc,
            "msg": msg[:80],
            "sev": sev,
            "source_line": source_line,
        })

    return errors

def collect_sources(klee_dir, errors):
    # get the source code so the web analyzer can show it
    seen = set()
    sources = {}

    for e in errors:
        loc = e.get("loc", "unknown")
        if loc == "unknown":
            continue
        try:
            src_file, _ = loc.rsplit(":", 1)
            if src_file in seen:
                continue
            seen.add(src_file)
            src_path = Path(src_file)
            if not src_path.is_absolute():
                src_path = klee_dir.parent / src_path
            if src_path.exists():
                sources[src_file] = src_path.read_text(errors="replace")
        except Exception:
            pass

    return sources

def make_report(info, errors, ktests):
    # terminal report for the vibes
    if info.get("paths"):
        cov = "{:.1f}%".format(info.get("done", 0) / info.get("paths", 1) * 100)
    else:
        cov = "N/A"

    lines = [
        "=" * 60,
        "          KLEE ERROR TRACKER REPORT",
        "=" * 60,
        "Command : {}".format(info.get("cmd", "?")),
        "Started : {}".format(info.get("started", "?")),
        "Elapsed : {}".format(info.get("elapsed", "?")),
        "",
        "--- PATH STATS (the important numbers) ---",
        "  Paths explored  : {}".format(info.get("paths", 0)),
        "  Paths completed : {}  ({} coverage)".format(info.get("done", 0), cov),
        "  Instructions    : {:,}".format(info.get("instrs", 0)),
        "  Solver queries  : {:,}".format(info.get("queries", 0)),
        "  Test cases made : {}".format(info.get("tests", 0)),
        "",
        "--- ERRORS FOUND: {} ---".format(len(errors)),
    ]

    if errors:
        lines.append("")
        for e in errors:
            lines.append("  [{}]".format(e["file"]))
            lines.append("    Where  : {}".format(e["loc"]))
            lines.append("    What   : {}".format(e["msg"]))
            if e.get("source_line"):
                lines.append("    Line   : {}".format(e["source_line"]))
            lines.append("")
    else:
        lines.append("  Zero Errors")

    lines.append("")
    lines.append("--- TEST CASES GENERATED: {} ---".format(len(ktests)))

    if ktests:
        for k in ktests:
            lines.append("  {}".format(k.name))
    else:
        lines.append("  No .ktest Files Found")

    lines.append("=" * 60)

    return "\n".join(lines)

def make_html(klee_dir, info, errors, ktests):
    # keeping the big fancy html exactly how you like it
    paths = info.get("paths", 0)
    done = info.get("done", 0)

    if paths:
        cov = round(done / paths * 100, 1)
    else:
        cov = 0

    if errors:
        err_bg = "#FCEBEB"
        err_col = "#791F1F"
        err_lbl = str(len(errors))
    else:
        err_bg = "#EAF3DE"
        err_col = "#27500A"
        err_lbl = "0 errors (wait really??)"

    pill_bg = {"high": "#FCEBEB", "medium": "#FAEEDA"}
    pill_col = {"high": "#791F1F", "medium": "#633806"}
    dot_col  = {"high": "#E24B4A", "medium": "#EF9F27"}

    err_html = ""

    for e in errors:
        source_snippet = ""
        if e.get("source_line"):
            source_snippet = """
        <code style="display:block;margin-top:6px;padding:6px 10px;background:#f5f4f0;
             border-left:3px solid #ccc;border-radius:4px;font-size:12px;
             color:#333;white-space:pre">{}</code>""".format(
                e["source_line"]
                    .replace("&", "&amp;")
                    .replace("<", "&lt;")
                    .replace(">", "&gt;")
            )

        err_html += """
      <div style="display:flex;align-items:flex-start;gap:10px;padding:9px 0;
           border-bottom:0.5px solid #e8e6df">
        <code style="min-width:100px;font-size:13px;padding-top:2px">{}</code>
        <div style="flex:1">
          <code style="font-size:12px;color:#666">{}</code>
          {}
        </div>
        <span style="font-size:11px;padding:2px 8px;border-radius:20px;white-space:nowrap;
              background:{};color:{}">{}</span>
        <div style="width:10px;height:10px;border-radius:50%;margin-top:4px;flex-shrink:0;
             background:{}"></div>
      </div>""".format(
            e["type"], e["loc"], source_snippet,
            pill_bg.get(e["sev"], "#eee"), pill_col.get(e["sev"], "#333"),
            e["test_id"], dot_col.get(e["sev"], "#888")
        )

    if not err_html:
        err_html = "<p style='color:#3B6D11;font-size:13px'>No Errors Found!</p>"

    ktest_html = ""
    for k in ktests:
        ktest_html += (
            '<span style="font-size:11px;padding:2px 8px;border-radius:20px;'
            'background:#f0efea;color:#555;margin:2px;font-family:monospace">{}</span>'
        ).format(k.name)

    if not ktest_html:
        ktest_html = "<span style='color:#888'>Seems Wrong</span>"

    instrs = info.get("instrs", 0)
    if instrs >= 1000000:
        instr_fmt = "{:.1f}M".format(instrs / 1000000)
    else:
        instr_fmt = "{:,}".format(instrs)

    sources = collect_sources(klee_dir, errors)
    sources_json = json.dumps(sources)

    src_options = ""
    for fname in sources:
        src_options += '<option value="{n}">{s}</option>'.format(
            n=fname, s=Path(fname).name
        )

    prefill = ""
    if sources:
        first_code = next(iter(sources.values()))
        prefill = (first_code
                   .replace("&", "&amp;")
                   .replace("<", "&lt;")
                   .replace(">", "&gt;"))

    src_select = (
        '<select id="srcSelect"><option value="">Load Source File...</option>'
        + src_options + '</select>'
    ) if src_options else ''

    donut_data = "[{}, {}]".format(done, paths - done)

    return """<!DOCTYPE html>
<html><head>
<meta charset="UTF-8">
<title>klee report - {name}</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.js"></script>
<style>
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{font-family:-apple-system,sans-serif;background:#f5f4f0;color:#1a1a1a;padding:20px}}
  h1{{font-size:18px;font-weight:500;margin-bottom:4px}}
  .meta{{font-size:12px;color:#888;font-family:monospace;margin-bottom:16px}}
  .grid{{display:grid;grid-template-columns:1fr 1.4fr;gap:12px;max-width:900px}}
  .card{{background:#fff;border:0.5px solid #ddd;border-radius:12px;padding:16px}}
  .label{{font-size:10px;letter-spacing:.08em;color:#aaa;text-transform:uppercase;margin-bottom:10px}}
  .stat{{background:#f5f4f0;border-radius:8px;padding:10px}}
  .stat-n{{font-size:20px;font-weight:500}}
  .stat-l{{font-size:11px;color:#888}}
  .hr{{border-top:0.5px solid #e8e6df;margin:14px 0}}
  .btn{{display:inline-flex;align-items:center;gap:6px;font-size:12px;padding:6px 12px;
        border:0.5px solid #ccc;border-radius:8px;background:#fff;color:#1a1a1a;
        cursor:pointer;font-family:inherit}}
  .btn:hover{{background:#f5f4f0}}
  .btn:disabled{{opacity:0.5;cursor:not-allowed}}
  .btn-dark{{background:#1a1a1a;color:#fff;border-color:#1a1a1a}}
  .btn-dark:hover{{background:#333}}
  textarea{{width:100%;font-family:monospace;font-size:12px;padding:10px;
            border:0.5px solid #e0deda;border-radius:8px;background:#faf9f7;
            color:#1a1a1a;resize:vertical;line-height:1.6;box-sizing:border-box}}
  textarea:focus{{outline:none;border-color:#aaa}}
  select{{font-size:12px;padding:5px 8px;border:0.5px solid #ccc;border-radius:8px;
          background:#fff;color:#1a1a1a;font-family:inherit;cursor:pointer}}
  .acard{{background:#fff;border:0.5px solid #e8e6df;border-radius:8px;padding:10px 12px;margin-bottom:8px}}
  .ahdr{{display:flex;align-items:center;gap:8px;margin-bottom:6px;flex-wrap:wrap}}
  .adot{{width:8px;height:8px;border-radius:50%;flex-shrink:0}}
  .apill{{font-size:11px;padding:2px 8px;border-radius:20px;margin-left:auto;white-space:nowrap}}
  .asnip{{display:block;padding:6px 10px;background:#f5f4f0;border-left:3px solid #ccc;
          border-radius:4px;font-size:12px;color:#333;margin:4px 0;white-space:pre;overflow-x:auto}}
  @media(max-width:600px){{.grid{{grid-template-columns:1fr}}}}
</style>
</head><body>

<h1>klee error tracker </h1>
<div class="meta">{cmd} · started {started} · elapsed {elapsed}</div>

<div class="grid">
  <div class="card">
    <div class="label">where paths went</div>
    <div style="position:relative;width:140px;height:140px;margin:0 auto 12px">
      <canvas id="donut"></canvas>
      <div style="position:absolute;inset:0;display:flex;flex-direction:column;
           align-items:center;justify-content:center;pointer-events:none">
        <span style="font-size:20px;font-weight:500">{paths_fmt}</span>
        <span style="font-size:11px;color:#888">paths</span>
      </div>
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-bottom:14px">
      <span style="font-size:12px;color:#666">explored: <b>{paths}</b></span>
      <span style="font-size:12px;color:#666">completed: <b>{done}</b></span>
    </div>

    <div class="hr"></div>
    <div class="label">coverage</div>
    <div style="height:8px;border-radius:4px;background:#f0efea;overflow:hidden;display:flex">
      <div style="background:#1D9E75;width:{cov}%"></div>
      <div style="background:#F09595;flex:1"></div>
    </div>
    <div style="display:flex;justify-content:space-between;font-size:11px;color:#888;margin-top:4px">
      <span>covered {cov}%</span><span>uncovered {uncov}%</span>
    </div>

    <div class="hr"></div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
      <div class="stat"><div class="stat-l">queries</div><div class="stat-n">{queries}</div></div>
      <div class="stat"><div class="stat-l">test cases</div><div class="stat-n">{tests}</div></div>
      <div class="stat"><div class="stat-l">instructions</div><div class="stat-n">{instrs}</div></div>
      <div class="stat" style="background:{err_bg}">
        <div class="stat-l">errors</div>
        <div class="stat-n" style="color:{err_col}">{err_lbl}</div>
      </div>
    </div>
  </div>

  <div class="card">
    <div class="label">errors</div>
    {err_html}
    <div class="hr"></div>
    <div class="label">test cases klee made</div>
    <div style="display:flex;flex-wrap:wrap;gap:3px">{ktest_html}</div>
  </div>
</div>

<!-- code analyzer -->
<div style="max-width:900px;margin-top:12px">
  <div class="card">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;flex-wrap:wrap;gap:8px">
      <div class="label" style="margin-bottom:0">code analyzer</div>
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        {src_select}
        <label style="cursor:pointer">
          <input type="file" id="fileInput" accept=".c,.cpp,.h" style="display:none">
          <span class="btn">&#8593; import .c file</span>
        </label>
        <button class="btn btn-dark" id="analyzeBtn" onclick="analyze()">&#128269; analyze</button>
        <button class="btn" onclick="clearAnalyzer()" style="color:#888;border-color:#e8e6df">clear</button>
        <span id="astatus" style="font-size:12px;color:#888"></span>
      </div>
    </div>
    <textarea id="codeInput" rows="14" placeholder="Import or Paste C code here">{prefill}</textarea>
    <div id="aresults" style="margin-top:14px"></div>
  </div>
</div>

<script>
var SOURCES = {sources_json};

document.getElementById('fileInput').addEventListener('change', function(e) {{
  var file = e.target.files[0];
  if (!file) return;
  var reader = new FileReader();
  reader.onload = function(ev) {{
    document.getElementById('codeInput').value = ev.target.result;
    document.getElementById('astatus').textContent = 'loaded ' + file.name;
  }};
  reader.readAsText(file);
}});

var sel = document.getElementById('srcSelect');
if (sel) {{
  sel.addEventListener('change', function() {{
    var k = this.value;
    if (k && SOURCES[k]) {{
      document.getElementById('codeInput').value = SOURCES[k];
      document.getElementById('astatus').textContent = 'loaded ' + k.split('/').pop();
    }}
  }});
}}

function clearAnalyzer() {{
  document.getElementById('codeInput').value = '';
  document.getElementById('aresults').innerHTML = '';
  document.getElementById('astatus').textContent = '';
}}

function analyze() {{
  var code = document.getElementById('codeInput').value.trim();
  if (!code) {{ document.getElementById('astatus').textContent = 'Paste some code'; return; }}
  var errors = staticAnalyze(code);
  renderResults(errors);
  document.getElementById('astatus').textContent = 'done';
}}

function staticAnalyze(code) {{
  var lines = code.split('\\n');
  var errors = [];

  var checks = [
    {{
      test: function(line) {{
        if (/^\s*#/.test(line)) return false;
        var stripped = line.replace(/\/\/.*$/, '').replace(/>=/g, '').replace(/<=/g, '');
        return /[^<>!\/]\s*\/\s*[^\/\*=]/.test(stripped);
      }},
      type: 'div_by_zero',
      severity: 'high',
      desc: 'this line divides by a variable that could be zero — klee will find that input and report it as an error',
      fix: 'add klee_assume(denom != 0) before this line'
    }},
    {{
      test: function(line) {{
        return /\[\s*\w+\s*\]/.test(line) && !/klee_assume/.test(line);
      }},
      type: 'mem_fault',
      severity: 'high',
      desc: 'accessing an array with an unconstrained index — klee might try a value that goes past the end of the array',
      fix: 'add klee_assume to constrain the index within array bounds'
    }},
    {{
      test: function(line) {{
        return /\bassert\s*\(/.test(line);
      }},
      type: 'assert_fail',
      severity: 'medium',
      desc: 'klee will try every possible input combination to find one that breaks this assertion',
      fix: 'make sure all paths leading here satisfy the condition'
    }},
    {{
      test: function(line) {{
        return /\*\s*\w+/.test(line) && !/malloc|calloc/.test(line) && !/\*\//.test(line) && !/^\s*#/.test(line);
      }},
      type: 'null_deref',
      severity: 'high',
      desc: 'this pointer could be null — reading or writing through a null pointer will crash the program',
      fix: 'check pointer is non-null before dereferencing'
    }},
    {{
      test: function(line) {{
        return /malloc\s*\(/.test(line) && !/if\s*\(/.test(line);
      }},
      type: 'null_deref',
      severity: 'medium',
      desc: 'malloc can fail and return null, but the return value is never checked here',
      fix: 'check if malloc returned NULL before using the pointer'
    }}
  ];

  var seen = {{}};

  for (var i = 0; i < lines.length; i++) {{
    var line = lines[i].trim();
    if (!line || /^\/\//.test(line)) continue;

    for (var c = 0; c < checks.length; c++) {{
      var chk = checks[c];
      var key = chk.type + ':' + i;
      if (seen[key]) continue;
      if (chk.test(line)) {{
        seen[key] = true;
        errors.push({{
          type: chk.type,
          severity: chk.severity,
          line: i + 1,
          code: lines[i].trim(),
          desc: chk.desc,
          fix: chk.fix
        }});
      }}
    }}
  }}

  if (/klee_make_symbolic/.test(code) && !/klee_assume/.test(code)) {{
    errors.push({{
      type: 'missing_assume',
      severity: 'low',
      line: null,
      code: null,
      desc: 'symbolic variables have no constraints, so klee will explore every possible value including negatives, zero, and huge numbers',
      fix: 'add klee_assume() to constrain symbolic values to a reasonable range'
    }});
  }}

  return errors;
}}

function esc(s) {{
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}}

function renderResults(errors) {{
  var results = document.getElementById('aresults');
  var sevBg  = {{high:'#FCEBEB', medium:'#FAEEDA', low:'#EAF3DE'}};
  var sevCol = {{high:'#791F1F', medium:'#633806', low:'#27500A'}};
  var sevDot = {{high:'#E24B4A', medium:'#EF9F27', low:'#639922'}};

  if (!errors.length) {{
    results.innerHTML = '<div style="display:flex;align-items:center;gap:10px;padding:12px 14px;background:#EAF3DE;border-radius:8px;border:0.5px solid #C0DD97"><span style="font-size:16px">&#10003;</span><div><p style="font-size:13px;font-weight:500;color:#27500A;margin:0">No issues. Run KLEE to Make Sure</p></p></div></div>';
    return;
  }}

  var html = '';
  for (var i = 0; i < errors.length; i++) {{
    var e = errors[i];
    var sev = e.severity || 'medium';
    html += '<div style="display:flex;align-items:flex-start;gap:10px;padding:9px 0;border-bottom:0.5px solid #e8e6df">';
    html += '<div class="adot" style="background:' + (sevDot[sev]||'#888') + ';margin-top:3px"></div>';
    html += '<div style="flex:1">';
    html += '<code style="font-size:12px;font-weight:500">' + esc(e.type) + '</code>';
    if (e.line) html += '<span style="font-size:11px;color:#888;margin-left:8px">line ' + e.line + '</span>';
    if (e.code) html += '<code class="asnip">' + esc(e.code) + '</code>';
    if (e.desc) html += '<p style="font-size:12px;color:#666;margin:4px 0 0">' + esc(e.desc) + '</p>';
    html += '</div>';
    html += '<span class="apill" style="background:' + (sevBg[sev]||'#eee') + ';color:' + (sevCol[sev]||'#333') + '">' + sev + '</span>';
    html += '</div>';
  }}
  results.innerHTML = html;
}}

new Chart(document.getElementById('donut'), {{
  type: 'doughnut',
  data: {{ datasets: [{{
    data: {donut_data},
    backgroundColor: ['#1D9E75', '#F09595'],
    borderWidth: 0
  }}] }},
  options: {{
    cutout: '65%',
    responsive: true,
    maintainAspectRatio: false,
    plugins: {{ legend: {{ display: false }}, tooltip: {{ enabled: false }} }}
  }}
}});
</script>
</body></html>""".format(
        name=klee_dir.name,
        cmd=info.get("cmd", "?"),
        started=info.get("started", "?"),
        elapsed=info.get("elapsed", "?"),
        paths_fmt="{:,}".format(paths),
        paths=paths,
        done=done,
        cov=cov,
        uncov=round(100 - cov, 1),
        queries="{:,}".format(info.get("queries", 0)),
        tests=info.get("tests", 0),
        instrs=instr_fmt,
        err_bg=err_bg,
        err_col=err_col,
        err_lbl=err_lbl,
        err_html=err_html,
        ktest_html=ktest_html,
        src_select=src_select,
        prefill=prefill,
        sources_json=sources_json,
        donut_data=donut_data,
    )


def main():
    if len(sys.argv) < 2:
        print("usage: python3 klee_error_tracker.py <klee-output-dir>")
        sys.exit(1)

    klee_dir = Path(sys.argv[1])

    if not klee_dir.exists():
        print("Can't Find {}".format(klee_dir))
        sys.exit(1)

    info = parse_info(klee_dir)
    errors = parse_errors(klee_dir)
    ktests = sorted(klee_dir.glob("*.ktest"))

    report = make_report(info, errors, ktests)
    print(report)

    Path("klee_error_report.txt").write_text(report)

    out = Path("klee_error_report.html")
    out.write_text(make_html(klee_dir, info, errors, ktests), encoding="utf-8")

    print("  paths: {}  errors: {}  tests: {}".format(
        info.get("paths", 0),
        len(errors),
        len(ktests)
    ))

    webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()




