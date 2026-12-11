"use strict";
const $ = (s) => document.querySelector(s);
const content = $("#content");
const state = { view: "overview", project: "", catalog: null, generation: 0 };
const titles = {
  overview: "研究总览",
  experiments: "实验浏览器",
  results: "研究结果",
  quality: "数据质量",
  evidence: "证据状态",
  reports: "报告与里程碑",
};
const labels = { status: "状态" };
const missing = (v) => v === null || v === undefined || v === "";
const text = (v) =>
  missing(v)
    ? "未知 / 不可计算"
    : typeof v === "object"
      ? JSON.stringify(v)
      : String(v);
function el(tag, value, cls) {
  const n = document.createElement(tag);
  if (value !== undefined) n.textContent = text(value);
  if (cls) n.className = cls;
  return n;
}
function append(parent, ...children) {
  children.forEach((n) => parent.append(n));
  return parent;
}
function panel(title) {
  const p = el("article", undefined, "panel");
  if (title) p.append(el("h2", title));
  content.append(p);
  return p;
}
function note(parent, message) {
  parent.append(el("p", message, "note"));
}
function button(label, action) {
  const b = el("button", label);
  b.type = "button";
  b.addEventListener("click", () => guard(action));
  return b;
}
function badge(value) {
  const b = el("span", "● " + value, "status");
  b.dataset.status = value;
  return b;
}
function link(report) {
  const a = el("a", report.name, "report");
  a.href = "/report?" + new URLSearchParams({ id: report.id });
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}
function jsonDetails(parent, title, data) {
  const d = el("details");
  append(d, el("summary", title), el("pre", JSON.stringify(data, null, 2)));
  parent.append(d);
  return d;
}
function stats(items) {
  const g = el("div", undefined, "grid");
  items.forEach(([label, value, sub]) => {
    const s = el("div", undefined, "stat");
    append(s, el("div", label, "muted"), el("div", value, "value"));
    if (sub) s.append(el("small", sub));
    g.append(s);
  });
  content.append(g);
}
function table(parent, rows, columns) {
  if (!rows.length) {
    parent.append(
      el("p", "没有匹配的记录。未保存的数据不会自动补造。", "empty"),
    );
    return;
  }
  const wrap = el("div", undefined, "table-wrap"),
    t = el("table"),
    head = el("tr");
  columns.forEach((k) => head.append(el("th", labels[k] || k)));
  const thead = el("thead");
  thead.append(head);
  t.append(thead);
  const body = el("tbody");
  rows.forEach((row) => {
    const tr = el("tr");
    columns.forEach((k) => {
      const td = el("td");
      const v = row[k];
      td.append(v instanceof Node ? v : document.createTextNode(text(v)));
      tr.append(td);
    });
    body.append(tr);
  });
  append(t, body);
  append(wrap, t);
  parent.append(wrap);
}
function select(parent, label, values, value, onchange) {
  const l = el("label", label),
    s = el("select");
  for (const [v, name] of values) {
    const o = el("option", name);
    o.value = v;
    s.append(o);
  }
  s.value = value;
  s.addEventListener("change", () => guard(() => onchange(s.value)));
  append(l, s);
  parent.append(l);
  return s;
}
async function api(path, params = {}) {
  const r = await fetch(path + "?" + new URLSearchParams(params));
  const d = await r.json();
  if (!r.ok) throw new Error(d.error);
  return d;
}
let busy = false;
async function guard(action) {
  if (busy) return;
  busy = true;
  const controls = [...document.querySelectorAll("button,input,select")].map(
    (n) => [n, n.disabled],
  );
  controls.forEach(([n]) => {
    n.disabled = true;
  });
  $("#message").textContent = "";
  try {
    await action();
  } catch (e) {
    $("#message").textContent = e.message;
  } finally {
    controls.forEach(([n, disabled]) => {
      n.disabled = disabled;
    });
    busy = false;
  }
}
const selectedProjects = () =>
  state.catalog.projects.filter(
    (p) => !state.project || p.id === state.project,
  );
function projectReports(parent, id) {
  const p = state.catalog.projects.find((p) => p.id === id);
  if (!p) return;
  p.reports
    .filter((r) => r.name.endsWith(".md"))
    .forEach((r) => parent.append(link(r)));
  if (p.missing.length) note(parent, "缺失证据：" + p.missing.join("、"));
}
async function overview() {
  const experiments = await api("/api/experiments", {
    limit: 5,
    ...(state.project ? { project: state.project } : {}),
  });
  stats([
    ["已发现实验定义", experiments.experiment_count, "来自显式配置的 Tracker"],
    ["匹配运行记录", experiments.total],
    ["研究项目", selectedProjects().length],
  ]);
  const p = panel("研究任务状态");
  note(
    p,
    "软件验收、研究执行和证据阻塞相互独立。执行 SUCCEEDED 不自动升级为 RESEARCH_COMPLETED。",
  );
  table(
    p,
    selectedProjects().map((r) => ({
      project: r.title,
      status: badge(r.status),
      raw_status: r.raw_status,
      source: r.status_source,
      report: r.reports.find((x) => x.name.endsWith(".md"))
        ? link(r.reports.find((x) => x.name.endsWith(".md"))) : "UNKNOWN",
    })),
    ["project", "status", "raw_status", "source", "report"],
  );
  const recent = panel("最近实验");
  const rows = experiments.rows.filter(
    (r) => !state.project || r.project === state.project,
  );
  table(recent, rows, [
    "id",
    "project",
    "model",
    "date",
    "execution_status",
    "status",
  ]);
  if (!experiments.experiment_count)
    note(
      recent,
      "尚未配置本地 ExperimentTracker。公开研究摘要可独立浏览；不会把报告伪装成已发现的实验记录。",
    );
  const results = panel("最近研究结果 · 按已有证据展示");
  selectedProjects().forEach((project) => {
    const d = el("div");
    append(d, el("h3", project.title), badge(project.status));
    if (project.description) note(d, project.description);
    projectReports(d, project.id);
    results.append(d);
  });
  note(results, "未保存的研究时间为 UNKNOWN；不按文件修改时间推断最近执行。");
}
async function experiments() {
  const p = panel("实验记录与历史比较");
  const f = el("div", undefined, "filters");
  p.append(f);
  const filters = {};
  let offset = 0;
  const fields = [
    ["project", "任务", state.project],
    ["date", "日期前缀（YYYY-MM-DD）", ""],
    ["model", "模型", ""],
    ["strategy", "策略", ""],
  ];
  for (const [key, label, value] of fields) {
    const l = el("label", label),
      i = el("input");
    i.value = value;
    i.addEventListener("change", () => {
      filters[key] = i.value;
    });
    filters[key] = value;
    append(l, i);
    f.append(l);
  }
  select(
    f,
    "研究状态",
    [
      ["", "全部"],
      ...[
        "SOFTWARE_ACCEPTED",
        "RESEARCH_COMPLETED",
        "PARTIAL",
        "BLOCKED",
        "NOT_RUN",
        "UNKNOWN",
      ].map((s) => [s, s]),
    ],
    "",
    (v) => {
      filters.status = v;
    },
  );
  select(
    f,
    "执行状态",
    [
      ["", "全部"],
      ...["NOT_RUN", "UNKNOWN", "RUNNING", "SUCCEEDED", "FAILED"].map((s) => [
        s,
        s,
      ]),
    ],
    "",
    (v) => {
      filters.execution_status = v;
    },
  );
  const body = el("div"),
    detail = el("div"),
    comparison = el("div");
  const chosen = new Map();
  f.append(
    button("筛选", () => {
      offset = 0;
      return load();
    }),
  );
  p.append(body, detail, comparison);
  async function load() {
    const d = await api("/api/experiments", { ...filters, offset, limit: 25 });
    body.replaceChildren();
    table(
      body,
      d.rows.map((r) => {
        const c = el("input");
        c.type = "checkbox";
        c.setAttribute("aria-label", "比较 " + r.id);
        const key = r.store + ":" + r.id;
        c.checked = chosen.has(key);
        c.addEventListener("change", () => {
          if (c.checked) chosen.set(key, r);
          else chosen.delete(key);
        });
        return {
          ...r,
          choose: c,
          id: button(r.id, async () => {
            const data = await api("/api/experiment", {
              store: r.store,
              id: r.id,
            });
            detail.replaceChildren();
            const section = jsonDetails(
              detail,
              "实验详情 · 配置、身份、环境、证据",
              data,
            );
            section.open = true;
            const project = state.catalog.projects.find(
              (p) => p.id === r.project,
            );
            project?.reports.forEach((report) => detail.append(link(report)));
          }),
        };
      }),
      [
        "choose",
        "id",
        "project",
        "strategy",
        "model",
        "date",
        "execution_status",
        "status",
        "sha256",
      ],
    );
    pager(
      body,
      d,
      () => {
        offset -= 25;
        return load();
      },
      () => {
        offset += 25;
        return load();
      },
    );
  }
  comparison.append(
    button("比较已选运行（同一 Tracker，2–10 条）", async () => {
      const rows = [...chosen.values()];
      if (
        rows.length < 2 ||
        rows.length > 10 ||
        new Set(rows.map((r) => r.store)).size !== 1
      )
        throw new Error("请选择同一 Tracker 的 2–10 条运行。");
      const d = await api("/api/compare", {
        store: rows[0].store,
        ids: rows.map((r) => r.id).join(","),
      });
      comparison.querySelector("details")?.remove();
      jsonDetails(comparison, "比较结果 · 原有身份兼容规则", d).open = true;
    }),
  );
  note(
    p,
    "字段缺失为 UNKNOWN。复现信息仅展示记录，不执行命令，不跟随外部产物路径。",
  );
  await load();
}
function pager(parent, d, previous, next) {
  const bar = el("div", undefined, "pager");
  const prev = button("上一页", previous),
    following = button("下一页", next);
  prev.disabled = d.offset === 0;
  following.disabled = d.offset + d.limit >= d.total;
  append(
    bar,
    prev,
    el(
      "span",
      `第 ${d.total ? d.offset + 1 : 0}–${Math.min(d.offset + d.limit, d.total)} 条 / ${d.total}`,
      "muted",
    ),
    following,
  );
  parent.append(bar);
}
async function csvBrowser(parent, id, title) {
  const outer = el("div");
  parent.append(outer);
  outer.append(el("h3", title));
  const f = el("div", undefined, "filters"),
    body = el("div");
  outer.append(f, body);
  let offset = 0;
  const selected = Object.create(null);
  const controls = new Map();
  const boundary = el("p", "", "note");
  outer.append(boundary);
  function updateControls(maxFilters) {
    const active = Object.keys(selected).length;
    boundary.textContent = `已启用 ${active} / ${maxFilters} 个筛选条件；取消条件后可选择其他列。`;
    controls.forEach((control, key) => {
      for (const option of control.options)
        option.disabled = option.value !== "" && active >= maxFilters && !("filter." + key in selected);
    });
  }
  async function load(first = false) {
    const d = await api("/api/table", { id, ...selected, offset, limit: 25 });
    if (first)
      for (const key of Object.keys(d.options))
        if (d.options[key])
          controls.set(key, select(
            f,
            Object.hasOwn(labels, key) ? labels[key] : key,
            [["", "全部"], ...d.options[key].map((v) => [v, v])],
            "",
            (v) => {
              if (v === "") delete selected["filter." + key];
              else selected["filter." + key] = v;
              offset = 0;
              updateControls(d.max_filters);
              return load();
            },
          ));
    updateControls(d.max_filters);
    body.replaceChildren();
    table(body, d.rows, d.columns);
    pager(
      body,
      d,
      () => {
        offset -= 25;
        return load();
      },
      () => {
        offset += 25;
        return load();
      },
    );
  }
  await load(true);
}
async function projectView(category) {
  const projects = selectedProjects().filter((p) => p.category === category);
  if (!projects.length) {
    panel().append(el("p", "当前范围未配置此类项目。", "empty"));
    return;
  }
  for (const project of projects) {
    const p = panel(project.title);
    p.append(badge(project.status));
    if (project.description) note(p, project.description);
    const summary = await api("/api/evidence", { project: project.id });
    jsonDetails(p, "结果摘要与证据字段 · null ≠ 0", summary).open = true;
    if (Object.keys(project.provenance).length)
      jsonDetails(p, "原始来源与历史定位", project.provenance);
    for (const report of project.reports)
      if (report.name.endsWith(".csv"))
        await csvBrowser(p, report.id, report.name);
      else if (report.name.endsWith(".png")) {
        const image = el("img");
        image.src = "/report?" + new URLSearchParams({ id: report.id });
        image.alt = report.name;
        p.append(image);
      }
    projectReports(p, project.id);
  }
}
const results = () => projectView("results");
const quality = () => projectView("quality");
const evidence = () => projectView("evidence");
async function reports() {
  for (const project of selectedProjects()) {
    const p = panel(project.title);
    p.append(badge(project.status));
    project.reports.forEach((r) => p.append(link(r)));
    if (project.missing.length) note(p, "缺失：" + project.missing.join("、"));
  }
  const p = panel("PR / CI / 里程碑 · 本地记录");
  note(p, "本地记录和显式链接不是 GitHub 实时状态；不会认证、同步或自动轮询。");
  const records = state.catalog.milestones.filter(
    (m) => !state.project || m.project === state.project,
  );
  table(
    p,
    records.map((m) => {
      let url;
      try {
        url = new URL(m.url);
      } catch {
        url = null;
      }
      const a = el("a", m.pr || "GitHub");
      if (url?.protocol === "https:" && url.hostname === "github.com") {
        a.href = url.href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
      }
      const report = selectedProjects()
        .flatMap((p) => p.reports)
        .find((r) => r.id === m.report);
      return { ...m, report: report ? link(report) : "UNKNOWN", link: a };
    }),
    [
      "project",
      "pr",
      "title",
      "status",
      "snapshot_at",
      "source",
      "report",
      "experiment_identity",
      "link",
    ],
  );
}
const views = { overview, experiments, results, quality, evidence, reports };
async function render() {
  const generation = ++state.generation;
  content.replaceChildren();
  $("#page-title").textContent = titles[state.view];
  document.querySelectorAll("nav button").forEach((b) => {
    if (b.dataset.view === state.view) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  await views[state.view]();
  if (generation !== state.generation) return;
}
document.querySelectorAll("nav button").forEach((b) =>
  b.addEventListener("click", () =>
    guard(async () => {
      state.view = b.dataset.view;
      await render();
    }),
  ),
);
$("#project").addEventListener("change", () =>
  guard(async () => {
    state.project = $("#project").value;
    await render();
  }),
);
guard(async () => {
  state.catalog = await api("/api/overview");
  state.catalog.projects.forEach((p) => {
    const o = el("option", p.title);
    o.value = p.id;
    $("#project").append(o);
  });
  await render();
});
