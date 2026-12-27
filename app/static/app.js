const $ = (s) => document.querySelector(s),
  $$ = (s) => Array.from(document.querySelectorAll(s)),
  U = (a) => Array.from(new Set(a.filter(Boolean)));
let data,
  sid,
  meta,
  Q,
  Z,
  S,
  opts,
  view = 0,
  f = {},
  more = false,
  sort = 0,
  focus = null,
  page = 1,
  requestNo = 0,
  timer,
  aux,
  stack = [],
  cells = [];
const review = location.pathname === "/review",
  B = (id) => Z.find((x) => x.z == id) || { bank: "Нет номера", risks: [] },
  esc = (s) =>
    String(s)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
function safe(x) {
  return typeof x === "string"
    ? esc(x)
    : Array.isArray(x)
      ? x.map(safe)
      : x && typeof x === "object"
        ? Object.fromEntries(Object.entries(x).map(([k, v]) => [k, safe(v)]))
        : x;
}
function raw(s) {
  let t = document.createElement("textarea");
  t.innerHTML = s;
  return t.value;
}
const url = (path) => "/api/" + sid + "/" + path,
  params = () => new URLSearchParams({ ...f, sort, page, view }),
  date = (t) => (t ? t.slice(0, 10).split("-").reverse().join(".") : "—");
async function get(path, init) {
  const r = await fetch(path, init);
  if (!r.ok)
    throw Error(
      {
        401: "Нет доступа",
        403: "Нет доступа",
        404: "Источник или срез недоступен",
        409: "Данные изменились. Обновите срез.",
        422: "Проверьте значения полей",
      }[r.status] || "Ошибка загрузки",
    );
  return safe(await r.json());
}
function fail(err) {
  drawer(
    "Ошибка",
    '<p class="red">' +
      esc(err.message) +
      '</p><a href="/">Вернуться в реестр</a>',
  );
}
window.onunhandledrejection = (e) => fail(e.reason);

const paths = {
  mail: "M3 5h18v14H3z M3 6l9 7 9-7",
  grid: "M3 4h18v16H3z M3 9h18M3 14h18M9 9v11",
  box: "M4 3h12l4 4v14H4z M14 3v6h6M8 13h8M8 17h5",
  chart: "M4 3v17h17M9 15V9m5 6V5m5 10v-4",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2",
  right: "M9 6l6 6-6 6",
  download: "M12 3v12m-5-5 5 5 5-5 M4 15v5h16v-5",
  flag: "M5 21V4q4-2 8 0t7 0v10q-3 2-7 0t-8 0",
  search: "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0M16 16l5 5",
  filter: "M3 7h5m5 0h8M3 17h10m5 0h3M8 5h5v4H8zM13 15h5v4h-5z",
  menu: "M3 6h18M3 12h18M3 18h18",
  x: "M5 5l14 14M19 5L5 19",
  check: "M4 12l5 5L20 6",
  warn: "M12 3l10 17H2zM12 9v4m0 3v.2",
  save: "M12 20V4m-5 5 5-5 5 5",
  layers: "M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5",
  calendar: "M3 5h18v16H3z M3 10h18 M8 3v4m8-4v4",
  sort: "M7 4v16m-4-4 4 4 4-4M17 20V4m-4 4 4-4 4 4",
};
const I = (k, w = 17) =>
  `<svg width="${w}" height="${w}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[k]}"/></svg>`;
const d = (t) =>
    t ? t.slice(8, 10) + "." + t.slice(5, 7) + ", " + t.slice(11, 16) : "Нет",
  si = (x) => S.indexOf(x.status),
  openQ = (x) => si(x) < 3,
  late = (x) => x.late,
  st = (x) =>
    `<span class="pill p${si(x)}"><span class="dot"></span>${x.status}</span>`;
const views = [
    "Реестр запросов",
    "Заявки ЗРДС",
    "Аналитика",
    "Сводка на 09:00",
    "Журнал обработки",
  ],
  icons = ["grid", "layers", "chart", "mail", "clock"],
  gb = (z) => Q.filter((x) => x.z == z),
  shortBank = (z) => z.bank.replace("На рассмотрении Сбера", "На рассмотрении"),
  risk = (z) =>
    z.risks.length
      ? `<span class="warn">${I("flag", 13)} ${z.risks.map((r) => r.type).join(", ")}</span>`
      : '<span class="muted mini">Не обнаружены</span>';
const ms = [
  ["ЗРДС", "layers", "", () => true],
  ["Запросы", "grid", "", () => true],
  ["Требуют ответа", "mail", "amber", openQ],
  ["Просрочены", "clock", "red", late],
  ["ЗРДС с рисками", "flag", "amber", (x) => B(x.z).risks.length],
  ["На проверке", "search", "blue", (x) => si(x) == 3],
];
const extra = {
  topic: "Тематика",
  risk: "Тип риска",
  auditor: "Автор запроса",
  author: "Автор ответа",
  section: "Раздел",
  riskstate: "Состояние риска",
  replyday: "Дата ответа",
  term: "Срок",
  bankopen: "Решение Сбера",
};
function nav() {
  $("aside").innerHTML =
    `<div class="brand"><div class="logo">${I("mail", 22)}</div><div>ЗРДС<small>Коммерция</small></div></div><nav>${views.map((v, i) => (i == 0 ? '<div class="cap">Мониторинг</div>' : i == 3 ? '<div class="cap">Отчётность</div>' : "") + `<button data-v="${i}" class="${view == i ? "on" : ""}">${I(icons[i])}${v}</button>`).join("")}</nav><div class="foot"><button data-v="4" class="coverage"><b class="flex"><i class="dot ${data.partial ? "amber" : "green"}"></i>${data.stale ? "Срез устарел" : data.partial ? "Неполный охват" : "Срез сформирован"}</b><small>${meta.queue.pending} в очереди · ${meta.user.scope}</small><small>${date(data.asof)} · ${data.zone}</small></button><div class="profile"><div class="avatar">КД</div><div><b>${meta.user.name}</b><small>${review ? "Проверяющий" : "Только чтение"}</small></div></div></div>`;
  $("header").innerHTML =
    `<div class="crumb"><button class="mob" data-a="menu" aria-label="Меню">${I("menu")}</button>Коммерческая дирекция ${I("right", 13)}<b>${views[view]}</b></div><div class="flex"><button class="tag" data-v="4">${data.demo ? (data.partial ? "Демо · !" : "Демо") : data.partial ? "Неполно" : "Охват"}</button><select class="time" aria-label="Срез" id="snapshot">${meta.list.map((x, i) => '<option value="' + x.id + '" ' + (sid === x.id ? "selected" : "") + ">Срез " + date(x.at) + " в " + x.at.slice(11, 16) + " · " + x.id.slice(0, 4) + "</option>").join("")}</select></div>`;
  $("#snapshot").onchange = (e) => {
    sid = e.target.value;
    history.replaceState(null, "", "?snapshot=" + sid);
    reload();
  };
}
function sel(k, t) {
  return `<select data-f="${k}" aria-label="${t}"><option value="">${t}</option>${opts[k].map((a) => `<option ${esc(f[k]) == a ? "selected" : ""}>${a}</option>`).join("")}</select>`;
}
function draw() {
  nav();
  $(".page").innerHTML =
    `<div class="spread title"><div><h1>${view === 0 ? "Запросы аудиторов" : views[view]}</h1><small>${["Все доступные запросы ТеДо по заявкам на расходование денежных средств", "Ответы, решения Сбера и риски по каждой заявке", "С " + date(data.filters.from) + " по " + date(data.filters.to || data.asof) + ". Нажмите на показатель для детализации.", "Предпросмотр ежедневного письма. Отправка отключена.", "Обработка писем и вложений в доступной области"][view]}</small></div>${view < 3 && meta.user.rights.includes("export") ? `<div class="flex"><button class="btn" data-a="all">${I("download")} Excel · вся история</button><button class="btn primary" data-a="some">${I("download")} По фильтрам</button></div>` : ""}</div>${
      view < 3
        ? `<div id="kpi" class="box kpis"></div><div class="box" id="tools"><div class="flex tools"><div class="search">${I("search")}<input aria-label="Поиск" id="input" placeholder="Поиск по ЗРДС, запросу или тексту"></div>${sel("status", "Все статусы ответа")}${sel("bank", "Все статусы Сбера")}<button class="btn ${more ? "on" : ""}" data-a="more">${I("filter")} Фильтры</button><button class="reset" data-a="reset">Сбросить</button></div>${
            more
              ? '<div class="extra">' +
                Object.keys({
                  ...extra,
                  ...(view == 2 ? { grain: "Интервал" } : {}),
                })
                  .map((k) => "<label>" + extra[k] + sel(k, "Все") + "</label>")
                  .join("") +
                [
                  ["from", "С даты"],
                  ["to", "По дату"],
                  ["replyday", "Дата ответа"],
                ]
                  .map(
                    ([k, t]) =>
                      "<label>" +
                      t +
                      '<input type="date" data-f="' +
                      k +
                      '" value="' +
                      esc(f[k] || data.filters[k] || "") +
                      '"></label>',
                  )
                  .join("") +
                "</div>"
              : ""
          }<div id="chips"></div><div id="table"></div></div><div id="plots"></div>`
        : view == 3
          ? report()
          : journal()
    }`;
  if (view < 3) {
    $("#input").value = f.text || "";
    $("#input").oninput = (e) => {
      f.text = e.target.value;
      page = 1;
      clearTimeout(timer);
      timer = setTimeout(() => reload(true), 160);
    };
    $$("[data-f]").forEach(
      (n) =>
        (n.onchange = () => {
          f[n.dataset.f] = n.value;
          if (n.value === "Без вопросов") view = 1;
          if (n.value === "Без номера") view = 0;
          page = 1;
          reload();
        }),
    );
    refresh();
  }
}
function refresh() {
  let a = Q,
    z = Z,
    m = data.stats,
    t = data.total;
  $("#kpi").innerHTML = ms
    .map(
      ([n, i, c, b], j) =>
        `<button data-k="${j}" class="metric ${f.kpi == j ? "sel" : ""}"><small class="flex">${n}${I(i, 15)}</small><strong class="${c}">${[m.z, m.questions, m.open, m.late, m.risk_z, m.check][j]}</strong></button>`,
    )
    .join("");
  let chips = Object.keys(f)
    .filter((k) => f[k] && k != "text")
    .map(
      (k) =>
        `<button data-del="${k}" class="chip">${k == "kpi" ? ms[f[k]][0] : k == "ids" ? "Детализация" : esc(f[k])} ×</button>`,
    )
    .join("");
  $("#chips").innerHTML = chips
    ? '<div class="chips flex">' + chips + "</div>"
    : "";
  let count = view == 1 ? m.z : m.rows,
    foot = `<div class="bottom spread"><span>${m.questions} из ${t.questions} запросов · ${m.z} из ${t.z} ЗРДС</span><button data-a="undecided" class="link">Без решения Сбера · ${m.undecided} ЗРДС</button><span>Требуют ответа по ${m.open_z} ЗРДС</span>${count > 50 && view < 2 ? '<button data-a="prev">←</button>' + page + " / " + Math.ceil(count / 50) + '<button data-a="next">→</button>' : ""}</div>`;
  $("#table").innerHTML =
    (!count && view != 2
      ? '<div class="empty"><h2>Нет совпадений</h2><p>Попробуйте другой запрос или снимите фильтры.</p><button class="link" data-a="reset">Сбросить все фильтры</button></div>'
      : view == 0
        ? qtable(a)
        : view == 1
          ? ztable(z, a)
          : "") + foot;
  $("#plots").innerHTML = view == 2 ? analytics() : "";
}
function qtable(a) {
  return `<div class="scroll"><table><thead><tr><th><button data-a="sort">ЗРДС / ID ${sort ? (sort == 1 ? "↑" : "↓") : I("sort", 13)}</button></th><th>Запрос ТеДо</th><th>Статус ответа</th><th>Срок, ${data.zone === "Europe/Moscow" ? "МСК" : data.zone}</th><th>Последний ответ</th><th>Позиция Сбера</th><th>Открытые риски</th><th></th></tr></thead><tbody>${a.map((x) => `<tr data-q="${x.id}" data-for="${x.z}"><td><button class="link name" data-z="${x.z}">${x.z || "Без номера"}</button><small>${x.id}</small></td><td><button class="name" data-q="${x.id}" data-for="${x.z}">${x.title}</button><small>${x.auditor} · ${d(x.at)}</small></td><td>${st(x)}${x.age != null ? "<small>" + x.age + " ч</small>" : ""}</td><td data-l="Срок" class="nobr ${late(x) ? "red" : ""}">${x.due ? d(x.due) : '<span class="muted">Не указан</span>'}${late(x) ? '<small class="red">Просрочен</small>' : ""}</td><td data-l="Ответ" class="nobr">${x.reply ? d(x.reply) + "<small>" + x.author + "</small>" : si(x) == 3 ? '<span class="muted">Не проверен</span>' : '<span class="muted">Нет</span>'}</td><td data-l="Сбер">${shortBank(B(x.z))}</td><td data-l="Риски">${risk(B(x.z))}</td><td class="muted">${I("right", 15)}</td></tr>`).join("")}</tbody></table></div>`;
}
function ztable(z, a) {
  return `<div class="scroll"><table><thead><tr><th>Заявка</th><th>Запросов в выборке</th><th>По заявке в целом</th><th>Позиция Сбера</th><th>Риски</th><th></th></tr></thead><tbody>${z.map((v) => `<tr data-z="${v.z}"><td><button class="link name" data-z="${v.z}">${v.z}</button></td><td>${v.selected} из ${v.counts.reduce((a, b) => a + b, 0)}</td><td>${v.overall}</td><td>${v.bank}<small>${v.at ? d(v.at) : ""}</small></td><td>${risk(v)}</td><td>${I("right", 15)}</td></tr>`).join("")}</tbody></table></div>`;
}
function drawer(t, body) {
  if (!$("#modal").innerHTML) focus = document.activeElement;
  $("#modal").innerHTML =
    `<div class="overlay"><div class="drawer" role="dialog" aria-modal="true" aria-label="${t}"><div class="spread dhead"><b>${t}</b><button data-a="close" class="close" aria-label="Закрыть">${I("x", 20)}</button></div><div class="dmain">${body}</div></div></div>`;
  document.body.style.overflow = "hidden";
  $(".close").focus();
}
function closePanel() {
  stack = [];
  $("#modal").innerHTML = "";
  document.body.style.overflow = "";
  if (focus?.isConnected) focus.focus();
}
async function start() {
  meta = await get("/api/snapshots");
  sid =
    new URLSearchParams(location.search).get("snapshot") || meta.list[0]?.id;
  if (!sid) {
    $(".page").innerHTML = "<h1>Нет доступных срезов</h1>";
    return;
  }
  if (!meta.list.some((x) => x.id === sid)) throw Error("Срез недоступен");
  await reload();
}
async function reload(part = false) {
  const n = ++requestNo;
  const result = await get(url("registry?" + params()));
  let extra =
    view > 2 ? await get(url(view === 3 ? "report" : "journal")) : null;
  if (n !== requestNo) return;
  data = result;
  Q = data.rows;
  Z = data.objects;
  opts = data.opts;
  S = opts.status;
  aux = extra;
  if (part && view < 3 && $("#input")) refresh();
  else draw();
  if (data.stale || (!data.demo && data.partial))
    $(".title small").textContent =
      (data.stale ? "Устаревший срез. " : "") + raw(data.coverage);
}
function drill(filters) {
  return (
    cells.push(
      Object.fromEntries(Object.entries(filters).map(([k, v]) => [k, raw(v)])),
    ) - 1
  );
}
function analytics() {
  cells = [];
  const m = data.stats,
    a = data.analytics;
  const subtitles = [
    "Полный ответ · " + (m.percent == null ? "Нет данных" : m.percent + " %"),
    "Уникальные заявки",
    "Одна тема на запрос · доля открытых",
    "Уникальные заявки по типам",
  ];
  return (
    '<div class="grid" style="margin-top:16px">' +
    a.panels
      .map(([title, list], i) => {
        const max = Math.max(
          1,
          ...list.map((x) => x.count),
          i === 0 || i === 2 ? m.questions : i === 1 || i === 3 ? m.z : 0,
        );
        return `<div class="box pad"><h2>${title}</h2><small>${subtitles[i] || ""}</small>${list.map((x) => `<button class="bar" data-cell="${drill(x.filters)}"><span>${x.label}${x.share != null ? " · " + x.share + " %" : ""}</span><div class="track"><i style="width:${(100 * x.count) / max}%;background:${i === 3 ? "#d39054" : "#5484d2"}"></i></div><b>${x.count}</b></button>`).join("") || "<small>Нет данных</small>"}</div>`;
      })
      .join("") +
    "</div>" +
    `<div class="box pad metrics"><h2>Динамика · ${f.grain || "День"}</h2><small>Уникальные запросы · медиана первого ответа ${m.median == null ? "нет данных" : m.median + " ч"} · без темы ${m.unknown}</small><div class="series"><span>Период</span><span>Новые</span><span>Ответы</span><span>Повторы</span><span>Остаток</span>${a.series.map(([day, ...sets]) => "<span>" + date(day) + "</span>" + sets.map((ids) => '<button class="link" ' + (ids.length ? 'data-cell="' + drill({ ids: ids.join(",") }) + '"' : "disabled") + ">" + ids.length + "</button>").join("")).join("")}</div><p class="notice">${data.coverage}</p></div>`
  );
}
function report() {
  return `<div class="box sheet"><span class="tag">Черновик · ${data.demo ? "демонстрационные данные" : "предпросмотр"}</span><h2 style="margin-top:16px">${aux.subject}</h2><p>${aux.intro}</p>${aux.sections.map((s) => "<h3>" + s.title + " · " + s.count + "</h3>" + s.items.map((x) => `<button ${x.id ? 'data-q="' + x.id + '" data-for="' + x.z + '"' : 'data-z="' + x.z + '"'}><b class="link">${x.z || "Без номера"} ${x.id || ""}</b> · ${x.text}</button>`).join("")).join("")}<button class="btn" data-v="0">Перейти в реестр</button></div>`;
}
function sourceLink(v, title = "Открыть письмо") {
  return v
    ? `<button class="link source" data-source="${v}">${I("mail", 14)} ${title}</button>`
    : "";
}
function journal() {
  const j = aux;
  return `<div class="box pad">${data.coverage}<p class="notice">${meta.queue.pending} в очереди · ${j.parts.length} частей · ${j.fragments.length} фрагментов</p></div><div class="box list" style="margin-top:16px">${j.versions
    .sort((a, b) => a.sent.localeCompare(b.sent))
    .map((v) => {
      const parts = j.parts.filter((p) => p.version === v.id),
        files = parts.filter((p) => p.attachment === "true" && !p.parent),
        frags = j.fragments.filter((f) => f.version === v.id),
        problems =
          parts.some((p) => p.reason) ||
          frags.some((f) => f.issues.length) ||
          v.state != "done";
      return `<div class="row"><span class="muted">${d(v.sent)}</span><div><b>${v.paths.join(" · ")}</b><small>Вложения ${files.filter((p) => !p.reason).length} из ${files.length} · ${v.ms ?? "—"} мс · повторов ${Math.max(0, v.tries - 1)} · ${v.config?.model || ""} ${v.error || ""}</small><details ${problems ? "open" : ""}><summary>Этапы обработки</summary>${parts.map((p) => "<p>" + p.name + " · " + (p.reason || p.state) + " · " + p.ms + " мс" + (p.duplicate ? " · дубль" : "") + "</p>").join("")}${frags.map((f) => "<small>" + f.location + " · " + (f.state === "none" ? "Нет событий" : f.state) + " · вызовов " + f.calls + "</small>" + f.issues.map((x) => '<p class="amber">' + x.reason + "</p>" + (x.candidate ? "<pre>" + JSON.stringify(x.candidate, null, 2) + "</pre>" : "")).join("")).join("")}</details></div>${sourceLink(v.id, problems ? "Проверить" : "Открыть")}</div>`;
    })
    .join(
      "",
    )}${j.fixes.map((x) => '<p class="line">' + x.actor + " · " + x.at + " · " + x.reason + " · " + x.after_data.op + " → " + x.after_data.value + "</p>").join("")}</div>`;
}
function panel(title, body) {
  if ($(".drawer"))
    stack.push([
      $(".dhead b").textContent,
      $(".dmain").innerHTML,
      $(".drawer").scrollTop,
    ]);
  drawer(
    title,
    (stack.length
      ? '<button data-a="back" class="link">← Назад</button>'
      : "") + body,
  );
}
async function source(v) {
  const path = url("source/" + v),
    s = await get(path);
  panel(
    "Первоисточник",
    `<h2>${s.meta.subject}</h2><b>${s.meta.author} · ${s.meta.address}</b><small>${s.meta.date} → ${s.meta.to}</small><a href="${path}?file=true">Скачать EML</a>${s.parts
      .map(
        (p) =>
          `<h3>${p.name}</h3><small>${p.reason || p.state}</small>${!p.reason ? '<a href="' + path + "?file=true&part=" + p.id + '">Скачать часть</a>' : ""}${s.fragments
            .filter((x) => x.part === p.id)
            .map(
              (x) =>
                "<small>" + x.location + "</small><pre>" + x.body + "</pre>",
            )
            .join("")}`,
      )
      .join("")}`,
  );
}
function eventLine(e) {
  const title = {
    request: "Вопрос ТеДо",
    answer: "Ответ сотрудника",
    repeat: "Повторное требование",
    reaction: "Реакция ТеДо",
    clarification: "Уточнение",
    bank: "Позиция Сбера",
    risk: "Риск",
    condition: "Условие",
    correction: "Исправление",
  };
  const proof = (e.evidence || [])
    .map(
      (r) =>
        "<small>" +
        r.name +
        " · " +
        r.location +
        "</small>" +
        sourceLink(r.version),
    )
    .join("");
  return `<div class="tline"><b>${title[e.kind]}</b><small>${e.author} · ${d(e.at)}</small><p>${e.quote}</p><details><summary>${I("mail", 14)} Открыть фрагмент письма</summary><div class="callout">${e.summary}<small>${e.before || "—"} → ${e.after}</small>${proof || sourceLink(e.source)}</div></details></div>`;
}
function bank(z) {
  if (!z) return "<p>ЗРДС не установлена</p>";
  return `<h3>Позиция Сбера</h3><div class="line"><b>${z.bank}</b><small>${z.at ? d(z.at) + " · " + z.author : "В доступной переписке решения нет"}</small><p>${z.condition}</p>${z.doubt ? z.doubt + sourceLink(z.doubt_source) : ""}${z.history.length ? "<details><summary>История решений и рисков</summary>" + z.history.map(eventLine).join("") + "</details>" : ""}</div><h3>Открытые риски</h3>${z.risks.map((r) => `<div class="line"><b class="warn">${I("flag", 14)} ${r.type} · ${r.id}</b><p>${r.text}</p><small>${r.author} · ${d(r.at)}</small>${sourceLink(r.source)}</div>`).join("") || z.risk_note}`;
}
async function zcard(id) {
  let { object: z, rows: a } = await get(url("zrds/" + encodeURIComponent(id)));
  panel(
    "Заявка " + z.z,
    `<h2>Запросы по ${z.z}</h2><small>Всего запросов · ${a.length} · ${z.overall}</small>${a.map((x) => `<button class="wide line" data-q="${x.id}" data-for="${x.z}"><p class="link">${x.id} · ${x.title}</p><div style="margin-top:7px">${st(x)}</div></button>`).join("")}${bank(z)}`,
  );
}
function form(x) {
  return `<form class="review callout" data-id="${x.id}" data-zid="${x.z}"><h3>Исправление · ${sid.slice(0, 8)}</h3><label>Действие<select name="op"><option value="topic">Тема</option><option value="z">Номер ЗРДС</option><option value="status">Статус</option><option value="merge">Объединить с ID</option><option value="split">Выделить новый вопрос</option></select></label><label>Значение<input name="value" list="statuses" required></label><datalist id="statuses">${S.map((s) => "<option>" + s + "</option>").join("")}</datalist><label>Основание<input name="reason" required></label><button class="btn primary">Сохранить</button></form>`;
}
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  let b = e.target;
  const result = await get("/review/" + sid, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-ZRDS": "review" },
    body: JSON.stringify({
      id: b.dataset.id,
      z: b.dataset.zid,
      ...Object.fromEntries(new FormData(b)),
    }),
  });
  location.search = "?snapshot=" + result.id;
});
async function card(id, z) {
  let a = await get(url("question/" + encodeURIComponent(id)));
  let x = a.rows.find((q) => q.z === z) || a.rows[0];
  panel(
    "Запрос " + x.id,
    `${a.rows.map((y) => (y.z ? '<button class="link" data-z="' + y.z + '">' + y.z + " · Все вопросы по заявке " + I("right", 14) + "</button>" : "Без номера")).join(" ")}<h2>${x.title}</h2>${st(x)}<div class="callout"><b>${x.missing ? "Что осталось выяснить" : "Содержание ответа"}</b>${x.missing || x.answer || "Нет ответа"}</div><div class="line spread"><span class="muted">Срок ответа</span><b class="${x.late ? "red" : ""}">${x.due ? d(x.due) + (x.late ? " · Просрочен" : "") : "Не установлен"}</b></div><div class="line spread"><span class="muted">Реакция ТеДо</span><span>${x.reaction}</span></div><h3>История переписки</h3>${x.history.map(eventLine).join("")}${bank(a.objects.find((b) => b.z === x.z))}<p class="notice">${x.topic} · ${data.zone} · ${x.manual ? "Решение проверяющего" : "По доступной переписке"}</p>${review ? form(x) : ""}`,
  );
}
function exportDialog(all) {
  let m = all ? data.total : data.stats;
  panel(
    "Выгрузка Excel",
    `<h2>${all ? "Вся история" : "По текущим фильтрам"}</h2><p>Срез ${date(data.asof)} в ${data.asof.slice(11, 16)} · ${data.zone}</p><p>${!all && data.filters.from ? date(data.filters.from) : "С начала истории"} — ${date((!all && data.filters.to) || data.asof)}</p><div class="callout"><b>${m.rows} строк · ${m.questions} запросов · ${m.z} ЗРДС</b>${all ? "Фильтры экрана не влияют на полную выгрузку." : "Выбранные запросы и связанные с ними данные."}</div><a class="btn primary" download href="${url("excel/" + (all ? "all" : "some"))}?${params()}">${I("download")} Скачать .xlsx</a>`,
  );
}
document.addEventListener("keydown", (e) => {
  if (e.key == "Escape") {
    closePanel();
    $("aside").classList.remove("open");
  }
  if (e.key == "Tab" && $(".drawer")) {
    let a = $$(
      ".drawer button,.drawer summary,.drawer a,.drawer input,.drawer select",
    );
    if (e.shiftKey && document.activeElement === a[0]) {
      e.preventDefault();
      a.at(-1).focus();
    } else if (!e.shiftKey && document.activeElement === a.at(-1)) {
      e.preventDefault();
      a[0].focus();
    }
  }
});
document.addEventListener("click", (e) => {
  if (e.target.matches(".overlay")) return closePanel();
  if (!e.target.closest("aside")) $("aside").classList.remove("open");
  let b = e.target.closest("button,tr[data-q],tr[data-z]");
  if (!b || b.closest("form")) return;
  let { v, q, z, k, del, a, source: src, cell } = b.dataset;
  if (q) return card(q, b.dataset.for);
  if (z) return zcard(z);
  if (src) return source(src);
  if (a === "back") {
    let [title, body, top] = stack.pop();
    drawer(esc(title), body);
    $(".drawer").scrollTop = top;
    return;
  }
  if (a === "close") return closePanel();
  if (a === "menu") return $("aside").classList.add("open");
  if (["some", "all"].includes(a)) return exportDialog(a === "all");
  if (a === "prev" || a === "next") {
    page = Math.max(
      1,
      Math.min(
        page + (a === "prev" ? -1 : 1),
        Math.ceil((view === 1 ? data.stats.z : data.stats.rows) / 50),
      ),
    );
    return reload();
  }
  if (v !== undefined) {
    closePanel();
    view = +v;
    $("aside").classList.remove("open");
    window.scrollTo(0, 0);
  }
  if (k !== undefined) {
    if (view === 2 && !f.from) f.from = data.filters.from;
    if (k < 2) {
      view = +k === 0 ? 1 : 0;
      delete f.kpi;
    } else {
      f.kpi = f.kpi === k ? "" : k;
      view = k === "4" ? 1 : 0;
    }
  }
  if (del) delete f[del];
  if (cell !== undefined) {
    f = { ...f, from: data.filters.from, ...cells[cell] };
    view =
      (cells[cell].bank || cells[cell].risk) &&
      !cells[cell].status &&
      !cells[cell].topic
        ? 1
        : 0;
    window.scrollTo(0, 0);
  }
  if (a === "reset") {
    f = {};
    sort = 0;
    more = false;
  }
  if (a === "more") more = !more;
  if (a === "sort") sort = (sort + 1) % 3;
  if (a === "undecided") {
    if (view === 2 && !f.from) f.from = data.filters.from;
    f.bankopen = "Без решения";
    view = 1;
  }
  if (f.section === "Без вопросов") view = 1;
  page = 1;
  reload();
});
start();
