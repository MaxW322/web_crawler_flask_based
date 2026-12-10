"use strict";

async function api(url, data) {
  const options = data === undefined ? {} : {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content
    },
    body: JSON.stringify(data)
  };
  const response = await fetch(url, options);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.message || "请求失败，请重试。");
  return payload;
}

function notice(element, message, error = false) {
  element.textContent = message;
  element.hidden = !message;
  element.classList.toggle("error", error);
}

function formData(form) {
  return Object.fromEntries(new FormData(form));
}

function authentication() {
  const logout = document.querySelector("#logout");
  logout?.addEventListener("click", async () => {
    try {
      await api(logout.dataset.url, {});
      location.assign(document.querySelector(".brand").href);
    } catch (error) {
      notice(document.querySelector("#global-message"), error.message, true);
    }
  });
  const login = document.querySelector("#login-form");
  const register = document.querySelector("#register-form");
  const form = login || register;
  if (!form) return;
  const message = form.querySelector(".form-message");
  const captcha = login?.querySelector(".captcha img");
  const refresh = () => {
    if (!captcha) return;
    const url = new URL(captcha.src);
    url.searchParams.set("_", Date.now());
    captcha.src = url;
    form.elements.captcha.value = "";
  };
  login?.querySelector(".captcha").addEventListener("click", refresh);
  register?.querySelector(".send-code").addEventListener("click", async (event) => {
    if (!form.elements.mobile.reportValidity()) return;
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const result = await api(form.dataset.code, {mobile: form.elements.mobile.value});
      notice(message, "本机演示验证码 " + result.demo_code);
      form.elements.vercode.focus();
    } catch (error) {
      notice(message, error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(form);
    if (register && data.password !== data.confirmPassword) {
      notice(message, "两次输入的密码不一致。", true);
      return;
    }
    const submit = form.querySelector('[type="submit"]');
    submit.disabled = true;
    try {
      await api(form.dataset.url, data);
      location.assign(form.dataset.next);
    } catch (error) {
      notice(message, error.message, true);
      refresh();
      submit.disabled = false;
    }
  });
}

function crawl() {
  const form = document.querySelector("#crawl-form");
  if (!form) return;
  const button = form.querySelector("button");
  const progress = form.querySelector("progress");
  const message = form.querySelector(".form-message");
  const latest = form.querySelector(".latest-link");
  let active = false;
  let consecutiveErrors = 0;
  button.disabled = true;

  async function poll(jobId) {
    const url = new URL(form.dataset.progress, location.href);
    if (jobId) url.searchParams.set("job_id", jobId);
    try {
      const job = await api(url);
      consecutiveErrors = 0;
      if (job.state === "idle") {
        button.disabled = false;
        return;
      }
      active = ["queued", "running"].includes(job.state);
      button.disabled = active;
      progress.hidden = false;
      progress.value = job.n;
      notice(message, [job.status, job.message].filter(Boolean).join(" · "), job.state === "failed");
      latest.hidden = job.state !== "succeeded";
      if (job.result_url) latest.href = job.result_url;
      if (active) setTimeout(() => poll(job.job_id), 1000);
    } catch (error) {
      if (active && ++consecutiveErrors < 4) {
        setTimeout(() => poll(jobId), 2000);
        return;
      }
      active = false;
      button.disabled = false;
      notice(message, error.message, true);
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (active) return;
    active = true;
    consecutiveErrors = 0;
    button.disabled = true;
    latest.hidden = true;
    try {
      const result = await api(form.dataset.url, formData(form));
      await poll(result.job_id);
    } catch (error) {
      active = false;
      button.disabled = false;
      notice(message, error.message, true);
    }
  });
  poll();
}

function search() {
  const form = document.querySelector("#search-form");
  if (!form) return;
  const results = document.querySelector("#search-results");
  const status = document.querySelector("#search-status");
  const previous = document.querySelector("#previous");
  const next = document.querySelector("#next");
  const pageInfo = document.querySelector("#page-info");
  let page = 1;
  let generation = 0;

  async function load(wantedPage) {
    const serial = ++generation;
    const url = new URL(form.dataset.url, location.href);
    const {comment_text, limit} = formData(form);
    url.searchParams.set("comment_text", comment_text);
    url.searchParams.set("limit", limit);
    url.searchParams.set("page", wantedPage);
    status.textContent = "正在搜索…";
    previous.disabled = next.disabled = true;
    try {
      const data = await api(url);
      if (serial !== generation) return;
      page = wantedPage;
      results.replaceChildren();
      for (const entry of data.data) {
        const row = results.insertRow();
        row.insertCell().textContent = entry.comment_text;
        row.insertCell().textContent = entry.create_at;
      }
      status.textContent = data.count ? `共 ${data.count} 条评论` : "没有匹配的评论。";
      const pages = Math.max(1, Math.ceil(data.count / Number(limit)));
      pageInfo.textContent = `第 ${page} / ${pages} 页`;
      previous.disabled = page <= 1;
      next.disabled = page >= pages;
    } catch (error) {
      if (serial !== generation) return;
      results.replaceChildren();
      page = 1;
      pageInfo.textContent = "第 1 页";
      status.textContent = error.message;
    }
  }

  form.addEventListener("submit", (event) => { event.preventDefault(); load(1); });
  form.elements.limit.addEventListener("change", () => load(1));
  previous.addEventListener("click", () => load(page - 1));
  next.addEventListener("click", () => load(page + 1));
  load(1);
}

function element(tag, text, css) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (css) node.className = css;
  return node;
}

function dataTable(host, headings, rows) {
  const details = element("details", undefined, "chart-data");
  const wrap = element("div", undefined, "table-wrap");
  const table = element("table");
  const head = table.createTHead().insertRow();
  for (const heading of headings) {
    const cell = element("th", heading);
    cell.scope = "col";
    head.append(cell);
  }
  const body = table.createTBody();
  for (const row of rows) {
    const entry = body.insertRow();
    for (const value of row) entry.insertCell().textContent = value;
  }
  wrap.append(table);
  details.append(element("summary", "查看图表数据"), wrap);
  host.append(details);
}

function sentimentLegend() {
  const legend = element("div", undefined, "legend");
  legend.append(element("span", "积极词", "pos"), element("span", "消极词", "neg"));
  return legend;
}

function rangeControl(host, size, render) {
  if (size <= 36) {
    render(0, size);
    return;
  }
  const viewport = element("div", undefined, "range-nav");
  const back = element("button", "较早", "subtle");
  const forward = element("button", "较晚", "subtle");
  const label = element("span", undefined, "muted");
  label.setAttribute("aria-live", "polite");
  back.type = forward.type = "button";
  let end = size;
  function update() {
    const start = Math.max(0, end - 36);
    back.disabled = start === 0;
    forward.disabled = end === size;
    label.textContent = `${start + 1}–${end} / ${size}`;
    render(start, end);
  }
  back.addEventListener("click", () => { end = Math.max(36, end - 36); update(); });
  forward.addEventListener("click", () => { end = Math.min(size, end + 36); update(); });
  viewport.append(back, label, forward);
  host.append(viewport);
  update();
}

function plot(host, kind, data) {
  const candle = kind === "kline";
  const horizon = kind === "daily_horizon";
  const canvas = element("canvas");
  canvas.setAttribute("aria-hidden", "true");
  host.append(canvas);
  if (!candle && !horizon) host.append(sentimentLegend());
  let selected = data;
  function draw() {
    if (!canvas.isConnected) return;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    const context = canvas.getContext("2d");
    context.scale(ratio, ratio);
    context.font = "11px Segoe UI, sans-serif";
    context.fillStyle = "#526175";
    const left = 42, top = 14, right = width - 10, bottom = height - 31;
    const min = candle ? Math.min(...selected.map(row => row[1][2])) :
      Math.min(0, ...selected.map(row => horizon ? row.positive - row.negative : 0));
    const max = candle ? Math.max(...selected.map(row => row[1][3])) :
      Math.max(0, ...selected.map(row => horizon ? row.positive - row.negative : Math.max(row.positive, row.negative)));
    const spread = max - min || 1;
    const x = index => left + (index + 0.5) / selected.length * (right - left);
    const y = number => bottom - (number - min) / spread * (bottom - top);

    for (let tick = 0; tick <= 4; tick++) {
      const value = min + tick / 4 * spread;
      const height = y(value);
      context.strokeStyle = "#e3eaf2";
      context.beginPath();
      context.moveTo(left, height);
      context.lineTo(right, height);
      context.stroke();
      context.textAlign = "right";
      context.fillText(Number(value.toFixed(2)), left - 5, height + 4);
    }

    if (candle) {
      const bar = Math.max(2, Math.min(13, (right - left) / selected.length * .5));
      selected.forEach(([, [opening, closing, low, high]], index) => {
        context.fillStyle = context.strokeStyle = closing >= opening ? "#aa3957" : "#15715e";
        context.beginPath();
        context.moveTo(x(index), y(low));
        context.lineTo(x(index), y(high));
        context.stroke();
        context.fillRect(x(index) - bar / 2, Math.min(y(opening), y(closing)), bar, Math.max(1, Math.abs(y(opening) - y(closing))));
      });
    } else {
      const series = horizon ?
        [[row => row.positive - row.negative, "#0756a2"]] :
        [[row => row.positive, "#0756a2"], [row => row.negative, "#aa3957"]];
      for (const [values, color] of series) {
        context.strokeStyle = context.fillStyle = color;
        context.lineWidth = 2;
        context.beginPath();
        selected.forEach((row, index) => context.lineTo(x(index), y(values(row))));
        context.stroke();
        if (selected.length === 1) {
          context.beginPath();
          context.arc(x(0), y(values(selected[0])), 4, 0, Math.PI * 2);
          context.fill();
        }
      }
    }
    context.textAlign = "center";
    context.fillStyle = "#526175";
    const count = Math.min(selected.length, Math.max(2, Math.floor(width / 82)));
    for (let tick = 0; tick < count; tick++) {
      const index = Math.round(tick * (selected.length - 1) / Math.max(1, count - 1));
      const stamp = candle ? selected[index][0] : selected[index].day;
      const label = kind === "all_comment" ? stamp.slice(5).replace("T", " ") : stamp.slice(5);
      const halfLabel = context.measureText(label).width / 2 + 2;
      context.fillText(label, Math.max(halfLabel, Math.min(width - halfLabel, x(index))), bottom + 19);
    }
  }
  rangeControl(host, data.length, (start, end) => {
    selected = data.slice(start, end);
    draw();
  });
  new ResizeObserver(draw).observe(canvas);
  if (candle) {
    dataTable(host, ["交易日", "开盘", "收盘", "最低", "最高"], data.map(([day, values]) => [day, ...values]));
  } else {
    dataTable(host, ["日期", "积极词", "消极词", "净值"], data.map(row =>
      [row.day.replace("T", " "), row.positive, row.negative, row.positive - row.negative]));
  }
}

function ratioChart(host, kind, data) {
  const last = data.at(-1);
  const total = last.positive + last.negative;
  const ratio = total ? last.positive / total : 0;
  const section = element("div", undefined, "ratio");
  if (kind === "main_pie" && total) {
    const canvas = element("canvas", undefined, "donut");
    canvas.width = canvas.height = 150;
    canvas.setAttribute("aria-hidden", "true");
    const context = canvas.getContext("2d");
    const split = 2 * Math.PI * ratio - Math.PI / 2;
    for (const [start, end, color] of [[-Math.PI / 2, split, "#0756a2"], [split, 1.5 * Math.PI, "#aa3957"]]) {
      context.strokeStyle = color;
      context.lineWidth = 19;
      context.beginPath();
      context.arc(75, 75, 57, start, end);
      context.stroke();
    }
    section.append(canvas);
  } else if (total) {
    const meter = element("meter", undefined, "ratio-meter");
    meter.min = 0;
    meter.max = 1;
    meter.value = ratio;
    meter.setAttribute("aria-label", "积极词占比");
    section.append(meter);
  }
  const summary = element("div");
  summary.append(element("p", last.day, "muted"), element("p", `积极 ${last.positive} · 消极 ${last.negative}`));
  if (total) {
    summary.append(element("strong", `积极 ${(ratio * 100).toFixed(1)}% · 消极 ${((1 - ratio) * 100).toFixed(1)}%`));
  } else {
    summary.append(element("p", "当天未匹配到情绪词。", "muted"));
  }
  section.append(summary);
  host.append(section);
}

function calendar(host, data) {
  const grid = element("div", undefined, "calendar");
  grid.setAttribute("aria-hidden", "true");
  for (const day of ["一", "二", "三", "四", "五", "六", "日"]) grid.append(element("span", day));
  const values = new Map(data.map(row => [row.day, row.positive - row.negative]));
  const last = Date.parse(data.at(-1).day);
  const start = new Date(Math.max(Date.parse(data[0].day), last - 179 * 86400000));
  const threshold = Math.max(1, ...Array.from(values.values(), value => Math.abs(value))) / 2;
  for (let index = 0; index < (start.getUTCDay() + 6) % 7; index++) grid.append(element("span"));
  for (let stamp = start.getTime(); stamp <= last; stamp += 86400000) {
    const day = new Date(stamp).toISOString().slice(0, 10);
    const score = values.get(day);
    let color = "";
    if (score !== undefined) {
      color = score > 0 ? (score >= threshold ? "p2" : "p1") :
        score < 0 ? (-score >= threshold ? "n2" : "n1") : "neutral";
    }
    const cell = element("span", day.slice(-2), color ? "level-" + color : "");
    cell.title = day + (score === undefined ? " · 无评论" : " · 净值 " + score);
    grid.append(cell);
  }
  host.append(grid, element("p", "蓝色为正、粉色为负，颜色深浅表示净值大小。日历展示最近 180 天。", "muted"));
  dataTable(host, ["日期", "评论数", "净值"], data.map(row => [row.day, row.total, row.positive - row.negative]));
}

function wordCloud(host, data) {
  const cloud = element("div", undefined, "cloud");
  for (const [index, [word, count]] of data.entries()) {
    const item = element("span", word, "tier-" + (Math.floor(index / 8) + 1));
    item.title = word + " · " + count;
    cloud.append(item);
  }
  host.append(cloud);
  dataTable(host, ["热词", "出现次数"], data);
}

const renderChart = {
  calendar: (host, _kind, data) => calendar(host, data),
  main_wordcloud: (host, _kind, data) => wordCloud(host, data),
  main_liquid: ratioChart,
  main_pie: ratioChart,
};

async function chart(host, day) {
  const url = new URL(host.dataset.url, location.href);
  if (day) url.searchParams.set("day", day);
  const token = url.href;
  host.dataset.active = token;
  host.replaceChildren(element("p", "正在加载图表…", "muted"));
  try {
    const result = await api(url);
    if (token !== host.dataset.active) return;
    host.replaceChildren();
    if (!result.data.length) {
      host.append(element("p", "当前没有可绘制的数据。", "muted"));
      return;
    }
    const kind = host.dataset.chart;
    (renderChart[kind] || plot)(host, kind, result.data);
  } catch (error) {
    if (token !== host.dataset.active) return;
    host.replaceChildren(element("p", error.message, "notice error"));
  }
}

authentication();
crawl();
search();
for (const host of document.querySelectorAll("[data-chart]")) chart(host);
for (const select of document.querySelectorAll("[data-chart-date]")) {
  select.addEventListener("change", () => chart(document.getElementById(select.dataset.chartDate), select.value));
}
