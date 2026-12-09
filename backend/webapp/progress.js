/* My Progress (section 7): linking a UseMinute account, then the phone with its accepted, pending and
   rejected time and money, and the phone's recordings. */
(function () {
  "use strict";
  const { t, esc } = App;

  // ---- the period filter (PRG-5): applies to the whole screen, All time by default

  // Opening the app shows today's hours; a longer period is one tap away and stays chosen until the app closes
  App.period = { key: "today", start: null, end: null };

  function monthStart(iso) { return iso.slice(0, 8) + "01"; }
  function setPeriod(key) {
    const today = App.today;
    if (key === "today") App.period = { key, start: today, end: today };
    if (key === "all") App.period = { key, start: null, end: null };
    if (key === "month") App.period = { key, start: monthStart(today), end: today };
    if (key === "last") {
      const end = App.addDays(monthStart(today), -1);
      App.period = { key, start: monthStart(end), end };
    }
  }
  /** "Today" follows the calendar: an app left open past midnight shows the new day */
  function currentPeriod() {
    if (App.period.key === "today") setPeriod("today");
    return App.period;
  }
  function periodLabel() {
    const p = App.period;
    if (p.key === "custom") return `${App.day(p.start)} – ${App.day(p.end)}`;
    return t({ today: "Today", all: "All time", month: "This month", last: "Last month" }[p.key]);
  }
  App.periodChips = function (items) {
    items = items || [["today", "Today"], ["all", "All time"], ["month", "This month"], ["last", "Last month"], ["custom", "Custom"]];
    return `<div class="scroll-x" role="group" aria-label="${esc(t("Period"))}">${items.map(([k, label]) =>
      `<button class="pill" data-act="period" data-key="${k}" aria-pressed="${App.period.key === k}">${esc(k === "custom" && App.period.key === "custom" ? periodLabel() : t(label))}</button>`).join("")}</div>`;
  };
  App.actions.period = async (el) => {
    const key = el.dataset.key;
    if (key !== "custom") { setPeriod(key); return App.refresh(); }
    const range = await App.sheet({
      title: t("Custom period"),
      body: App.dateField({ name: "start", label: t("From"), value: App.period.start || monthStart(App.today), max: App.today,
          quick: [["1st of this month", monthStart(App.today)], ["1st of last month", monthStart(App.addDays(monthStart(App.today), -1))]] })
        + App.dateField({ name: "end", label: t("To"), value: App.period.end || App.today, max: App.today,
          quick: [["Today", App.today], ["Yesterday", App.addDays(App.today, -1)]] }),
      submit: t("Show"),
      onSubmit: (f) => {
        const start = App.readDate(f, "start", t("From")), end = App.readDate(f, "end", t("To"));
        if (start > end) throw new App.ApiError(400, { message: "Choose a start date before the end date" });
        return { start, end };
      },
    });
    if (range) { App.period = { key: "custom", ...range }; App.refresh(); }
  };

  // ---- pieces shared with Payments

  /** The phone's ID is the UseMinute email it records under (PRG-1) */
  App.phoneCard = function (p, opts = {}) {
    const money = (s) => (p[s].amount === null ? "—" : App.num(p[s].amount));
    const href = opts.href || `#/progress/phone?email=${encodeURIComponent(p.email)}${opts.user ? "&user=" + opts.user : ""}${opts.period ? "&period=" + opts.period : ""}`;
    return `<a class="card tap" href="${esc(href)}" style="text-decoration:none">
      <div class="phone"><div class="who"><div class="tile">${App.icon("phone", "sm")}</div>
        <div class="main" style="display:flex;flex-direction:column;gap:2px;min-width:0">
          <span class="mono ellipsis" style="font-size:13px;font-weight:500">${esc(p.email)}</span>
          <span class="muted" style="font-size:12px">${esc([p.phone_id, p.model || t("Phone model unknown"), App.dur(p.minutes)].filter(Boolean).join(" · "))}${p.current ? "" : " · " + esc(t("earlier email"))}</span>
        </div></div>${App.icon("next", "sm")}</div>
      ${App.bar(p)}
      <div class="parts">
        <div><span class="p c-acc">${Math.round(p.accepted.percent)}% · ${esc(App.dur(p.accepted.minutes))}</span><b>${esc(money("accepted"))}</b><span class="k">${esc(t("Earned"))}</span></div>
        <div><span class="p c-pen">${Math.round(p.pending.percent)}% · ${esc(App.recCount(p.pending.recordings))}</span><b>${esc(App.dur(p.pending.minutes))}</b><span class="k">${esc(t("Pending review"))}</span></div>
        <div><span class="p c-rej">${Math.round(p.rejected.percent)}% · ${esc(App.recCount(p.rejected.recordings))}</span><b>${esc(App.dur(p.rejected.minutes))}</b><span class="k">${esc(t("Rejected"))}</span></div>
      </div></a>`;
  };

  /** Total recording time and its three parts (PRG-4) */
  function totalHero(data) {
    const s = data.total, phones = data.phones.length;
    const part = (key, label, dot) => `<div><span class="k"><span class="dot ${dot}"></span>${esc(t(label))}</span>
      <span class="t">${esc(App.dur(s[key].minutes))}</span><span class="m">${esc(key === "accepted" ? App.money(s[key].amount) : App.recCount(s[key].recordings))}</span></div>`;
    return `<section class="hero">
      <div class="row"><span class="k">${esc(t(phones === 1 ? "Total · 1 phone" : "Total · {count} phones", { count: phones }))}</span>
        <span class="sub">${esc(periodLabel())}</span></div>
      <div style="display:flex;align-items:baseline;gap:8px;flex-wrap:wrap"><span class="big" style="font-size:44px">${esc(App.dur(s.minutes))}</span>
        <span style="font-size:14px;color:var(--hero-muted)">${esc(t("recorded"))}</span></div>
      ${App.bar(s)}
      <div class="split">${part("accepted", "Accepted", "acc")}${part("pending", "Pending", "pen")}${part("rejected", "Rejected", "rej")}</div>
    </section>`;
  }

  // ---- linking (section 7.1)

  function steps(now) {
    const names = ["Email", "Code", "Linked"];
    return `<ol class="steps" aria-label="${esc(t("Steps"))}">${names.map((n, i) =>
      `<li class="${i < now ? "done" : i === now ? "now" : ""}" ${i === now ? 'aria-current="step"' : ""}>${String(i + 1).padStart(2, "0")} ${esc(t(n))}</li>`).join("")}</ol>`;
  }
  function inviteFact(code) {
    return `<div class="fact"><div><span class="k">${esc(t("Invite code"))}</span><span class="v">${esc(code)}</span></div>
      <button class="iconbtn" data-act="copy" data-value="${esc(code)}" aria-label="${esc(t("Copy invite code"))}">${App.icon("copy", "sm")}</button></div>`;
  }
  /** No invite code yet: it comes from us, so the worker gets a direct way to ask for one */
  function contactCard() {
    const link = App.me.support;
    return `<div class="card" style="gap:10px"><b style="font-size:15px">${esc(t("Don't have an invite code?"))}</b>
      <p class="lead" style="font-size:14px;margin:0">${esc(t("Contact us and we will send you one. Then come back here and enter it."))}</p>
      ${link ? `<button class="btn ghost" data-act="open-link" data-url="${esc(link)}">${App.icon("chat", "sm")}${esc(t("Contact us"))}</button>` : ""}</div>`;
  }
  const linkInfo = () => App.info(t("One worker links one UseMinute email, which is one phone. To switch to another email later, use “Switch to another email” on My Progress."));
  const linkHead = (text) => App.head(t("01 — My Progress"), t("Link your UseMinute account")) + `<p class="lead">${esc(text)}</p>`;

  /** The email the worker typed is switched off on UseMinute: say so plainly and offer the two ways out */
  function offCard(email) {
    const link = App.me.support;
    return `<div class="card warn" role="alert" style="gap:10px">
      <div style="display:flex;gap:10px;align-items:flex-start">${App.icon("info", "sm c-pen")}
        <div style="display:flex;flex-direction:column;gap:4px;min-width:0"><b style="font-size:15px">${esc(t("This account is switched off on UseMinute"))}</b>
          <span class="mono ellipsis" style="font-size:13px">${esc(email)}</span></div></div>
      <p class="lead" style="font-size:14px;margin:0">${esc(t("It can't be linked. Enter the email of the UseMinute account your phone records under now, or ask us to switch this one back on."))}</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="btn sm" data-act="other-email">${esc(t("Use a different email"))}</button>
        ${link ? `<button type="button" class="btn sm ghost" data-act="open-link" data-url="${esc(link)}">${App.icon("chat", "sm")}${esc(t("Contact us"))}</button>` : ""}
      </div></div>`;
  }
  App.actions["other-email"] = () => {
    App.cache.offEmail = null;
    App.render(true).then(() => { const f = document.querySelector('[data-form="email"] input'); if (f) f.focus(); });
  };

  /** The linked email on My Progress: switched off on UseMinute (log out right here), or active (ask an
      Admin, who approves the switch), and where such a request stands */
  function accountBlock(s) {
    if (!s || s.step !== "linked") return "";
    const email = `<div><span class="k">${esc(t("UseMinute email"))}</span><span class="v">${esc(s.email)}</span></div>`;
    if (!s.account_active) {
      return `<div class="card warn" role="alert" style="gap:12px">
        <div style="display:flex;gap:10px;align-items:flex-start">${App.icon("info", "sm c-pen")}
          <div style="display:flex;flex-direction:column;gap:4px;min-width:0"><b style="font-size:15px">${esc(t("UseMinute switched your account off"))}</b>
            <span class="mono ellipsis" style="font-size:13px">${esc(s.email)}</span></div></div>
        <p class="lead" style="font-size:14px;margin:0">${esc(t("New recordings won't arrive on this email. Log out and link the email you record under now. What you earned so far stays yours."))}</p>
        <button class="btn" data-act="leave-email">${esc(t("Log out and use another email"))}</button>
        ${App.me.support ? `<button class="btn ghost" data-act="open-link" data-url="${esc(App.me.support)}">${App.icon("chat", "sm")}${esc(t("Contact us"))}</button>` : ""}
      </div>`;
    }
    let html = App.labelRow(t("Account"));
    const r = s.switch_request;
    if (r) {
      html += `<div class="card" style="gap:10px"><div>${App.chip(t("Waiting for admin"), "wait")}</div><div class="fact" style="border:0;padding:0">${email}</div>
        <p class="lead" style="font-size:14px;margin:0">${esc(t("You asked to log out of this email on {date}. An administrator will answer, and the bot will tell you.", { date: App.moment(r.created_at) }))}</p>
        ${r.reason ? `<p class="muted" style="font-size:13px;margin:0">“${esc(r.reason)}”</p>` : ""}
        <button class="linkbtn" style="align-self:flex-start;font-size:13px;text-decoration:underline" data-act="cancel-switch">${esc(t("Cancel request"))}</button></div>`;
      return html;
    }
    html += `<div class="card" style="gap:10px"><div class="fact" style="border:0;padding:0">${email}</div>
      ${s.switch_declined ? `<p class="c-rej" style="font-size:13px;margin:0">${esc(t("Your last request to switch was declined on {date}.", { date: App.moment(s.switch_declined.decided_at) }))}</p>` : ""}
      <button class="btn ghost" data-act="ask-switch">${esc(t("Switch to another email"))}</button></div>`;
    return html;
  }

  async function linkAction(path, body) {
    const state = await App.post(path, body);
    App.cache.link = state;
    App.me.linked = state.step === "linked";
    return state;
  }
  App.actions["leave-email"] = async () => {
    const s = App.cache.account;
    const ok = await App.sheet({
      title: t("Log out of {email}?", { email: s.email }),
      body: `<p class="lead">${esc(t("Recordings already counted stay in your earnings. Next you enter the email of your new UseMinute account and confirm it with a code."))}</p>`,
      submit: t("Log out"), danger: true,
      onSubmit: () => linkAction("/link/leave"),
    });
    if (!ok) return;
    App.cache.leftEmail = s.email;
    App.haptic("success");
    await App.render();
  };
  App.actions["ask-switch"] = async () => {
    const s = App.cache.account;
    const ok = await App.sheet({
      title: t("Switch to another email?"),
      body: `<p class="lead">${esc(t("{email} is active on UseMinute, so an administrator approves the switch. Once approved you enter the new email here. What you earned so far stays yours.", { email: s.email }))}</p>
        <label class="field"><span>${esc(t("Why do you want to switch? (optional)"))}</span>
          <textarea class="input" name="reason" maxlength="300" placeholder="${esc(t("For example: I got a new phone"))}"></textarea></label>`,
      submit: t("Send request"),
      onSubmit: (f) => linkAction("/link/switch-request", { reason: f.reason.value }),
    });
    if (ok) { App.toast(t("Request sent. The bot will tell you the answer.")); App.haptic("success"); await App.refresh(); }
  };
  App.actions["cancel-switch"] = async () => {
    const ok = await App.confirm(t("Cancel your request?"), t("You stay logged in to this email."), t("Cancel request"));
    if (!ok) return;
    try { await linkAction("/link/switch-request/cancel"); await App.refresh(); } catch (e) { App.toast(App.errorText(e)); }
  };

  function linkForm(s) {
    if (s.step === "invite") {
      const locked = s.locked_until && new Date(s.locked_until) > new Date();
      return backToChoice() + linkHead(t("To see your recordings and earnings, link the UseMinute account your phone records under. It takes three short steps."))
        + `<form class="card" data-form="invite">
          <label class="field"><span>${esc(t("Invite code"))}</span>
            <input class="input code" name="code" maxlength="12" autocomplete="off" autocapitalize="characters" spellcheck="false" ${locked ? "disabled" : ""} required></label>
          ${locked ? `<p class="error">${esc(t("Too many wrong codes. Try again in {minutes} min.", { minutes: Math.max(1, Math.ceil((new Date(s.locked_until) - new Date()) / 60000)) }))}</p>`
            : s.attempts_left < 5 ? `<small class="muted">${esc(t("Attempts left: {count}", { count: s.attempts_left }))}</small>` : ""}
          <button class="btn lg" ${locked ? "disabled" : ""}>${esc(t("Continue"))}</button></form>`
        + contactCard() + linkInfo();
    }
    if (s.step === "email") {
      const off = App.cache.offEmail;
      return backToChoice() + linkHead(t("Connect the email your phone records under. Your recordings and earnings will appear automatically."))
        + steps(0) + (App.cache.leftEmail ? App.info(t("You logged out of {email}. Its recordings stay in your earnings. Now enter the email of the account you record under.", { email: App.cache.leftEmail })) : "")
        + inviteFact(s.invite_code)
        + (off ? offCard(off) : "")
        + `<form class="card" data-form="email">
          <label class="field"><span>${esc(t(off ? "A different UseMinute email" : "Email of your UseMinute account"))}</span>
            <input class="input" type="email" name="email" inputmode="email" autocomplete="email" autocapitalize="off" spellcheck="false" placeholder="name@example.com" required></label>
          <small class="muted">${esc(t("We send a 6-digit code to this email to check it is yours."))}</small>
          <button class="btn lg">${esc(t("Send code"))}</button></form>` + linkInfo();
    }
    // the code step
    const wait = Math.max(0, Math.ceil((new Date(s.resend_at) - new Date()) / 1000));
    return linkHead(t("Connect the email your phone records under. Your recordings and earnings will appear automatically."))
      + steps(1)
      + `<div style="display:flex;flex-direction:column;gap:8px">${inviteFact(s.invite_code)}
        <div class="fact"><div><span class="k">${esc(t("UseMinute email"))}</span><span class="v">${esc(s.email)}</span></div>
          <button class="linkbtn" style="font-size:13px;text-decoration:underline" data-act="change-email">${esc(t("Change"))}</button></div></div>
      <form data-form="code" style="display:flex;flex-direction:column;gap:12px">
        <label for="d0" style="font-size:15px;font-weight:600">${esc(t("Enter the 6-digit code we emailed you"))}</label>
        <div class="digits">${[0, 1, 2, 3, 4, 5].map((i) =>
          `<input id="d${i}" inputmode="numeric" autocomplete="${i === 0 ? "one-time-code" : "off"}" aria-label="${esc(t("Digit {n}", { n: i + 1 }))}" ${s.code_active ? "" : "disabled"}>`).join("")}</div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
          <span style="font-size:13px" class="${s.code_active ? "muted" : "c-rej"}">${esc(s.code_active ? t("Code valid for 10 minutes") : t("This code no longer works. Ask for a new one."))}</span>
          <button type="button" class="linkbtn mono" style="font-size:13px" data-act="resend" data-at="${esc(s.resend_at)}" ${wait ? "disabled" : ""}>${esc(wait ? t("Resend in {time}", { time: clock(wait) }) : t("Resend code"))}</button>
        </div>
        <button class="btn lg" ${s.code_active ? "" : "disabled"}>${esc(t("Verify and link"))} ${App.icon("next", "sm")}</button>
      </form>` + linkInfo();
  }
  function clock(seconds) { return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`; }

  /** `s`: the linked state. A company phone (linked by its QR code) shows its ID; it had no email and code steps */
  function linkedView(s) {
    const fact = (k, v) => `<div class="fact" style="border:0;padding:0"><div><span class="k">${esc(t(k))}</span><span class="v">${esc(v)}</span></div></div>`;
    return App.head(t("01 — My Progress"), t(s.phone_id ? "Your company phone is linked" : "Your UseMinute account is linked")) + (s.phone_id ? "" : steps(3))
      + `<div class="card">${s.phone_id ? fact("Phone ID", s.phone_id) : ""}${fact(s.phone_id ? "Phone email" : "UseMinute email", s.email)}
        <p class="lead" style="font-size:14px">${esc(t("We are fetching your recordings from UseMinute now. The bot will tell you how many were found."))}</p>
        <button class="btn lg" data-act="see-phone">${esc(t("See my phone"))}</button></div>`;
  }

  async function submitLink(path, body, button) {
    if (button) button.disabled = true;
    try {
      const state = await App.post(path, body);
      App.cache.link = state;
      App.cache.offEmail = null;
      if (state.step !== "email") App.cache.leftEmail = null;
      if (state.step === "linked") {
        App.me.linked = true;
        App.cache.justLinked = state;
        App.haptic("success");
      }
      await App.render(true);
    } catch (e) {
      App.haptic("error");
      if (e.code === "account_off" && path === "/link/email") {
        App.cache.offEmail = (body.email || "").trim().toLowerCase();
        await App.render(true);
        return;
      }
      // the reason stays under the field until the next try, so it can be read while correcting
      const form = button && button.closest("form");
      let box = form && form.querySelector("[data-error]");
      if (form && !box) { box = document.createElement("p"); box.className = "error"; box.dataset.error = ""; form.querySelector("button:not([type=button])").before(box); }
      if (box) box.textContent = App.errorText(e); else App.toast(App.errorText(e));
      if (button) button.disabled = false;
      if (["invite_locked", "invite_inactive", "code_cancelled", "code_expired"].includes(e.code)) { App.cache.link = null; await App.render(true); }
    }
  }
  App.forms.invite = (f) => submitLink("/link/invite", { code: f.code.value }, f.querySelector("button"));
  App.forms.email = (f) => submitLink("/link/email", { email: f.email.value }, f.querySelector("button"));
  App.forms.code = (f) => {
    const code = [...f.querySelectorAll(".digits input")].map((i) => i.value).join("");
    if (code.length !== 6) { App.toast(t("Enter all 6 digits")); return; }
    return submitLink("/link/verify", { code }, f.querySelector('button:not([type="button"])'));
  };
  App.actions.resend = (el) => submitLink("/link/resend", {}, el);
  App.actions["change-email"] = (el) => submitLink("/link/change-email", {}, el);
  App.actions["see-phone"] = () => { App.cache.justLinked = null; App.render(); };

  function mountCode(main) {
    const boxes = [...main.querySelectorAll(".digits input")], form = main.querySelector('[data-form="code"]');
    // Several digits at once: the code pasted from the email, or the keyboard's own suggestion of it. A whole
    // code fills every box from the first; a shorter run goes on from the box it landed in. (The boxes
    // have no maxlength: with one, the browser cut a pasted code down to its first digit.)
    const spread = (from, digits) => {
      if (digits.length >= boxes.length) from = 0;
      digits.slice(0, boxes.length - from).split("").forEach((d, k) => (boxes[from + k].value = d));
      boxes[Math.min(from + digits.length, boxes.length - 1)].focus();
    };
    const send = () => {
      if (!form || !boxes.every((b) => b.value)) return;
      if (form.requestSubmit) form.requestSubmit();
      else form.querySelector('button:not([type="button"])').click(); // older iPhones have no requestSubmit
    };
    boxes.forEach((box, i) => {
      box.addEventListener("input", () => {
        const digits = box.value.replace(/\D/g, "");
        if (digits.length > 1) spread(i, digits);
        else {
          box.value = digits;
          if (digits && boxes[i + 1]) boxes[i + 1].focus();
        }
        send();
      });
      box.addEventListener("paste", (e) => {
        let digits = "";
        try { digits = (e.clipboardData.getData("text") || "").replace(/\D/g, ""); } catch (ex) { return; } // the browser pastes, "input" takes over
        e.preventDefault(); // whatever else was copied (spaces, words around the code) doesn't go into the box
        if (digits) { spread(i, digits); send(); }
      });
      box.addEventListener("focus", () => box.select()); // typing in a filled box replaces its digit
      box.addEventListener("keydown", (e) => { if (e.key === "Backspace" && !box.value && boxes[i - 1]) boxes[i - 1].focus(); });
    });
    if (boxes[0] && !boxes[0].disabled) boxes[0].focus();
    const resend = main.querySelector('[data-act="resend"]');
    if (resend) {
      clearInterval(App._timer);
      App._timer = setInterval(() => {
        if (!resend.isConnected) return clearInterval(App._timer);
        const wait = Math.max(0, Math.ceil((new Date(resend.dataset.at) - new Date()) / 1000));
        resend.disabled = wait > 0;
        resend.textContent = wait ? t("Resend in {time}", { time: clock(wait) }) : t("Resend code");
        if (!wait) clearInterval(App._timer);
      }, 1000);
    }
  }

  // ---- the screen

  App.page("progress", {
    section: "progress",
    async render() {
      if (App.cache.justLinked) return linkedView(App.cache.justLinked);
      if (App.me.mode === "entity") return entityView();
      currentPeriod();
      const [data, account] = await Promise.all([
        App.get("/progress", { start: App.period.start, end: App.period.end }),
        App.cache.link ? Promise.resolve(App.cache.link) : App.get("/link"),
      ]);
      if (!data.linked) {
        const state = account;
        App.cache.link = null;
        if (state.step === "linked") return linkedView(state); // linked a moment ago, elsewhere
        // first, how they record; someone already on the email or code step chose their own phone
        if (App.cache.mode === "entity" && state.step !== "code") return entityLogin();
        if (App.cache.mode === "company" && state.step !== "code") return companyPhone();
        if ((state.step === "invite" && App.cache.mode !== "individual") || App.cache.mode === "pick") {
          return chooser() + (data.phones.length ? App.labelRow(t("Earlier phone")) + data.phones.map((p) => App.phoneCard(p)).join("") : "");
        }
        let html = linkForm(state);
        if (data.phones.length) html += App.labelRow(t("Earlier phone")) + data.phones.map((p) => App.phoneCard(p)).join("");
        return html;
      }
      App.cache.link = null;
      App.cache.account = account;
      let html = App.head(t("01 — My Progress"), t("Recording time"));
      if (account.step === "linked" && !account.account_active) html += accountBlock(account);
      html += App.periodChips() + totalHero(data);
      html += App.labelRow(t("Your phone"), t("1 per worker")) + data.phones.map((p) => App.phoneCard(p)).join("");
      if (!data.total.recordings) {
        html += App.period.key === "all" ? App.info(t("No recordings were found yet. They appear here after UseMinute receives them."))
          : App.info(t(App.period.key === "today" ? "No recordings today yet. To see earlier days, choose another period above." : "No recordings in this period."));
      }
      if (data.rate_missing) html += App.info(t("Some recording time falls on days without a pay rate, so it is in no amount yet. An administrator sets the rate."), true);
      if (account.step === "linked" && account.account_active) html += accountBlock(account);
      html += App.note(t("Amounts in so'm") + " · " + App.synced(data.synced_at));
      return html;
    },
    mount(main) {
      mountCode(main);
    },
  });

  // ---- how they record: a company worker (Entity), a phone the company handed out, or their own phone (Individual)

  function chooser() {
    const card = (mode, icon, title, text) => `<button class="card tap choice" data-act="choose-mode" data-mode="${mode}">
      <div class="tile">${App.icon(icon, "sm")}</div>
      <span class="main"><b>${esc(t(title))}</b><span>${esc(t(text))}</span></span>${App.icon("next", "sm")}</button>`;
    return App.head(t("01 — My Progress"), t("How do you record?"))
      + `<p class="lead">${esc(t("Choose how you work, to see your recording hours."))}</p>`
      + card("entity", "badge", "Company worker", "The company gives you a camera or phone each day. Log in with the Unique ID on your badge.")
      + card("company", "scan", "Company phone", "The company gave you a phone to record on. Scan the QR code that came with it.")
      + card("individual", "phone", "Own phone", "You record on your own phone under your own UseMinute email. See your hours and earnings.");
  }
  function backToChoice() {
    return `<button class="linkbtn" style="align-self:flex-start;font-size:13px" data-act="choose-mode" data-mode="pick">‹ ${esc(t("How do you record?"))}</button>`;
  }
  App.actions["choose-mode"] = (el) => {
    App.cache.mode = el.dataset.mode || null;
    App.cache.entityTab = "id";
    App.cache.scan = null;
    App.cache.scanError = false;
    App.render();
    if (App.cache.mode === "company") scanPhone(); // a company phone: the scanner opens right away
  };
  App.actions["entity-tab"] = (el) => { App.cache.entityTab = el.dataset.tab; App.render(true); };

  function entityLogin() {
    const tab = App.cache.entityTab || "id";
    const tabs = `<div class="tabs" role="tablist">
      <button role="tab" data-act="entity-tab" data-tab="id" aria-selected="${tab === "id"}">${esc(t("Unique ID"))}</button>
      <button role="tab" data-act="entity-tab" data-tab="phone" aria-selected="${tab === "phone"}">${esc(t("Phone number"))} <span class="soon">${esc(t("Soon"))}</span></button></div>`;
    const form = tab === "id"
      ? `<form class="card" data-form="entity-id">
          <label class="field"><span>${esc(t("Unique ID"))}</span>
            <input class="input code" name="id" inputmode="numeric" pattern="[0-9 ]*" maxlength="14" autocomplete="off" placeholder="25177" required></label>
          <small class="muted">${esc(t("The number on your badge, under the QR code. Your supervisor knows it too."))}</small>
          <small class="muted">${esc(t("For your security, a Unique ID login lasts one hour."))}</small>
          <button class="btn lg">${esc(t("Log in"))}</button></form>`
      : `<div class="card" style="gap:12px">
          <label class="field"><span>${esc(t("Phone number"))}</span>
            <span class="prefixed"><span class="prefix mono">+998</span><input class="input" inputmode="tel" placeholder="90 123 45 67" disabled></span></label>
          ${App.info(t("Coming soon: logging in with your phone number. For now, use your Unique ID."))}
          <button class="btn lg" data-act="entity-tab" data-tab="id">${esc(t("Use my Unique ID"))}</button></div>`;
    return backToChoice() + App.head(t("01 — My Progress"), t("Company worker"))
      + `<p class="lead">${esc(t("See the cameras you wore and your recording hours, day by day."))}</p>` + tabs + form;
  }
  App.forms["entity-id"] = async (f) => {
    const button = f.querySelector("button");
    button.disabled = true;
    try {
      await App.post("/entity/login", { id: f.id.value });
      App.me = await App.get("/me");
      App.watchSession();
      App.cache.mode = null;
      App.ent = { day: App.today, view: "day", showDays: false, cal: false, calMonth: null };
      App.haptic("success");
      await App.render();
    } catch (e) {
      App.haptic("error");
      let box = f.querySelector("[data-error]");
      if (!box) { box = document.createElement("p"); box.className = "error"; box.dataset.error = ""; button.before(box); }
      box.textContent = App.errorText(e);
      button.disabled = false;
    }
  };

  // ---- a phone the company handed out. The QR code that comes with it carries the invite code, the phone's
  //      ID and the UseMinute email it records under; scanning it fills the three fields, and the phone is
  //      linked in one step (no code by email: that mailbox is the company's).

  /** Telegram's own QR scanner, in Telegram 6.4 or newer */
  const canScan = () => { const tg = App.tg; return !!(tg && tg.showScanQrPopup && tg.isVersionAtLeast && tg.isVersionAtLeast("6.4")); };
  /** What a company phone's QR code says, or null for any other QR code */
  function readPhoneCode(text) {
    let d = null;
    try { d = JSON.parse(text); } catch (e) { return null; }
    if (!d || typeof d !== "object" || Array.isArray(d)) return null;
    const pick = (k) => (typeof d[k] === "string" || typeof d[k] === "number" ? String(d[k]).trim() : "");
    const found = { invite_code: pick("invite_code").toUpperCase(), phone_id: pick("phone_id").toUpperCase(), email: pick("email").toLowerCase() };
    return found.invite_code && found.phone_id && found.email ? found : null;
  }
  function scanPhone() {
    if (!canScan()) return;
    const open = () => App.tg.showScanQrPopup({ text: t("Point the camera at the QR code of your company phone").slice(0, 64) }, (text) => {
      const found = readPhoneCode(text);
      if (found) App.cache.scan = found;
      App.cache.scanError = !found;
      App.haptic(found ? "success" : "error");
      App.render(true);
      return true; // closes the scanner
    });
    try { open(); } catch (e) {
      // a scanner Telegram still counts as open (on a computer it never opens, and is never reported closed)
      try { App.tg.closeScanQrPopup(); open(); } catch (e2) { /* this Telegram has no scanner */ }
    }
  }
  App.actions["scan-phone"] = scanPhone;

  function companyPhone() {
    const s = App.cache.scan, ok = canScan();
    const onPhone = !!App.tg && ["android", "ios"].includes(App.tg.platform);
    const field = (label, name, cls = "") => `<label class="field"><span>${esc(t(label))}</span>
      <input class="input ${cls}" name="${name}" value="${esc(s ? s[name] : "")}" readonly tabindex="-1"></label>`;
    const scan = (cls, label) => `<button type="button" class="btn ${cls}" data-act="scan-phone" ${ok ? "" : "disabled"}>${App.icon("scan", "sm")}${esc(t(label))}</button>`;
    let html = backToChoice() + App.head(t("01 — My Progress"), t("Company phone"))
      + `<p class="lead">${esc(t("Scan the QR code of the phone the company gave you. It fills in the invite code, the phone's ID and the phone's email."))}</p>`;
    if (!ok || !onPhone) html += App.info(t("The scanner works in Telegram on a phone. Open the bot on your phone and choose “Company phone” again."), !ok);
    html += `<form class="card" data-form="company-phone">
        ${field("Invite code", "invite_code", "code")}${field("Phone ID", "phone_id", "code")}${field("Phone email", "email")}
        ${App.cache.scanError ? `<p class="error" role="alert">${esc(t("This is not a company phone's QR code. Scan the code that came with your phone."))}</p>` : ""}
        <small class="muted">${esc(t(s ? "Filled in from the QR code. If this is not your phone, scan again." : "The three fields are filled in when you scan the QR code."))}</small>
        ${s ? `<button class="btn lg">${esc(t("Link this phone"))}</button>${scan("ghost", "Scan again")}` : scan("lg", "Scan the QR code")}</form>`;
    return html + App.info(t("One worker links one phone. Your recordings and earnings appear here after it is linked."));
  }
  App.forms["company-phone"] = async (f) => {
    const s = App.cache.scan, button = f.querySelector("button:not([type=button])");
    if (!s || !button) return;
    button.disabled = true;
    try {
      const state = await App.post("/link/company-phone", s);
      App.cache.link = state;
      App.cache.scan = App.cache.mode = App.cache.leftEmail = App.cache.offEmail = null;
      App.cache.scanError = false;
      if (state.step === "linked") {
        App.me.linked = true;
        App.cache.justLinked = state;
        App.haptic("success");
      }
      await App.render(true);
    } catch (e) {
      App.haptic("error");
      let box = f.querySelector("[data-error]");
      if (!box) { box = document.createElement("p"); box.className = "error"; box.dataset.error = ""; button.before(box); }
      box.textContent = App.errorText(e);
      button.disabled = false;
    }
  };

  // ---- dates written out in the user's language: "Yak, 29-noyabr 2026", "Вс, 29 ноября 2026"

  const DOW = {
    en: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    uz: ["Dush", "Sesh", "Chor", "Pays", "Juma", "Shan", "Yak"],
    ru: ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"],
  };
  const MON = {
    en: ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
    uz: ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"],
    ru: ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"],
  };
  const weekday = (iso) => (new Date(iso + "T12:00:00Z").getUTCDay() + 6) % 7; // Monday 0
  /** "Sun, 29 November 2026"; short: "Sun, 29 Nov"; year false: "Sun, 29 November" */
  App.dateText = function (iso, { short = false, year = true } = {}) {
    const lang = DOW[App.lang] ? App.lang : "en";
    const [y, m, d] = iso.split("-").map(Number);
    let month = MON[lang][m - 1];
    if (short) month = month.slice(0, 3);
    const day = lang === "uz" ? `${d}-${month}` : `${d} ${month}`;
    return `${DOW[lang][weekday(iso)]}, ${day}${year && !short ? " " + y : ""}`;
  };
  function rangeText(a, b) {
    const lang = DOW[App.lang] ? App.lang : "en";
    const [, m1, d1] = a.split("-").map(Number), [, m2, d2] = b.split("-").map(Number);
    if (a === b) return App.dateText(a, { short: true });
    const mon = (m) => MON[lang][m - 1].slice(0, 3);
    if (m1 === m2) return lang === "uz" ? `${d1}–${d2}-${mon(m1)}` : `${d1}–${d2} ${mon(m1)}`;
    return lang === "uz" ? `${d1}-${mon(m1)} – ${d2}-${mon(m2)}` : `${d1} ${mon(m1)} – ${d2} ${mon(m2)}`;
  }

  // ---- a company worker's hours: the camera they wore each day, its time and the reasons for rejections.
  // Hours only: no money and no videos. A date bar on top picks the day (week strip, or the month calendar
  // under the date), and Day / Week / Month / All the period around it.

  App.ent = { day: null, view: "day", showDays: false, cal: false, calMonth: null };
  const VIEWS = [["day", "Day"], ["week", "Week"], ["month", "Month"], ["all", "All"]];
  const minDate = (a, b) => (a < b ? a : b);
  const mondayOf = (iso) => App.addDays(iso, -weekday(iso));

  function entRange() {
    const e = App.ent, today = App.today;
    if (e.view === "day") return { start: e.day, end: e.day };
    if (e.view === "week") { const mon = mondayOf(e.day); return { start: mon, end: minDate(App.addDays(mon, 6), today) }; }
    if (e.view === "month") {
      const first = monthStart(e.day), last = App.addDays(monthStart(App.addDays(first, 32)), -1);
      return { start: first, end: minDate(last, today) };
    }
    return { start: null, end: null };
  }
  function entCaption(data) {
    const e = App.ent, r = entRange();
    if (e.view === "all") return t("All days") + (data.first_day ? " · " + t("since {date}", { date: App.dateText(data.first_day, { short: true }) }) : "");
    if (e.view === "month") { const [y, m] = e.day.split("-").map(Number); return `${t(App.MONTHS[m - 1])} ${y}`; }
    return rangeText(r.start, r.end);
  }

  function dateBar(worn) {
    const e = App.ent, today = App.today, mon = mondayOf(e.day);
    const strip = [0, 1, 2, 3, 4, 5, 6].map((i) => {
      const iso = App.addDays(mon, i), lang = DOW[App.lang] ? App.lang : "en";
      const cls = [iso === e.day && e.view !== "all" ? "on" : "", iso === today ? "today" : "", worn.has(iso) ? "worn" : ""].join(" ");
      return `<button class="wd ${cls}" data-act="ent-day" data-day="${iso}" ${iso > today ? "disabled" : ""} aria-label="${esc(App.dateText(iso))}">
        <span class="dow">${esc(DOW[lang][i])}</span><span class="num">${Number(iso.slice(8))}</span></button>`;
    }).join("");
    return `<section class="card datebar">
      <div class="db-head">
        <button class="iconbtn" data-act="ent-step" data-step="-7" aria-label="${esc(t("Previous week"))}">${App.icon("back", "sm")}</button>
        <button class="db-label" data-act="ent-cal" aria-expanded="${e.cal}">${esc(App.dateText(e.day))} <span class="caret">▾</span></button>
        <button class="iconbtn" data-act="ent-step" data-step="7" ${App.addDays(mon, 7) > today ? "disabled" : ""} aria-label="${esc(t("Next week"))}">${App.icon("next", "sm")}</button>
      </div>
      ${e.cal ? monthGrid(worn) : ""}
      <div class="week">${strip}</div>
      <div class="tabs" role="tablist">${VIEWS.map(([k, label]) =>
        `<button role="tab" data-act="ent-view" data-view="${k}" aria-selected="${e.view === k}">${esc(t(label))}</button>`).join("")}</div>
    </section>`;
  }

  function monthGrid(worn) {
    const e = App.ent, today = App.today;
    const month = e.calMonth || e.day.slice(0, 7);
    const [y, m] = month.split("-").map(Number);
    const first = monthStart(month + "-01"), days = new Date(Date.UTC(y, m, 0)).getUTCDate();
    const prev = App.addDays(first, -1).slice(0, 7), next = App.addDays(first, 32).slice(0, 7);
    let cells = "";
    for (let i = 0; i < weekday(first); i++) cells += "<span></span>";
    for (let d = 1; d <= days; d++) {
      const iso = `${month}-${String(d).padStart(2, "0")}`;
      cells += `<button type="button" data-act="ent-pick" data-day="${iso}" ${iso > today ? "disabled" : ""}
        class="${iso === e.day ? "on" : ""}${iso === today ? " today" : ""}${worn.has(iso) ? " worn" : ""}">${d}</button>`;
    }
    return `<div class="cal"><div class="cal-head">
        <button type="button" class="iconbtn" data-act="ent-month" data-month="${prev}" aria-label="${esc(t("Previous month"))}">${App.icon("back", "sm")}</button>
        <b>${esc(t(App.MONTHS[m - 1]))} ${y}</b>
        <button type="button" class="iconbtn" data-act="ent-month" data-month="${next}" ${next > today.slice(0, 7) ? "disabled" : ""} aria-label="${esc(t("Next month"))}">${App.icon("next", "sm")}</button></div>
      <div class="cal-grid">${App.WEEKDAYS.map((w) => `<i>${esc(t(w))}</i>`).join("")}${cells}</div></div>`;
  }

  function pickDay(iso) {
    App.ent.day = minDate(iso, App.today);
    if (App.ent.view === "all") App.ent.view = "day";
    App.ent.cal = false;
    App.haptic("select");
    App.refresh();
  }
  App.actions["ent-day"] = (el) => pickDay(el.dataset.day);
  App.actions["ent-pick"] = (el) => pickDay(el.dataset.day);
  App.actions["ent-step"] = (el) => { App.ent.day = minDate(App.addDays(App.ent.day, Number(el.dataset.step)), App.today); App.refresh(); };
  App.actions["ent-cal"] = () => { App.ent.cal = !App.ent.cal; App.ent.calMonth = null; App.refresh(); };
  App.actions["ent-month"] = (el) => { App.ent.calMonth = el.dataset.month; App.refresh(); };
  App.actions["ent-view"] = (el) => { App.ent.view = el.dataset.view; App.ent.cal = false; App.refresh(); };
  App.actions["ent-days"] = () => { App.ent.showDays = !App.ent.showDays; App.refresh(); };
  App.actions["ent-open"] = (el) => { App.ent.view = "day"; pickDay(el.dataset.day); };

  function entityHero(data, caption) {
    const s = data.total;
    const part = (key, label, dot) => `<div><span class="k"><span class="dot ${dot}"></span>${esc(t(label))}</span>
      <span class="t">${esc(App.dur(s[key].minutes))}</span><span class="m">${esc(App.recCount(s[key].recordings))}</span></div>`;
    return `<section class="hero">
      <div class="row"><span class="k">${esc(t(data.days === 1 ? "Total · 1 day" : "Total · {count} days", { count: data.days }))}</span>
        <span class="sub ellipsis">${esc(data.cameras.join(", "))}</span></div>
      <div style="display:flex;align-items:baseline;gap:8px;flex-wrap:wrap"><span class="big" style="font-size:44px">${esc(App.dur(s.minutes))}</span>
        <span style="font-size:14px;color:var(--hero-muted)">${esc(t("recorded"))}</span></div>
      ${App.bar(s)}
      <div class="split">${part("accepted", "Accepted", "acc")}${part("pending", "Pending", "pen")}${part("rejected", "Rejected", "rej")}</div>
    </section>`;
  }

  /** 5.7/0.0/0.0 h: accepted, pending and rejected hours */
  const hrs = (x) => (x.minutes / 60).toFixed(1);
  const triple = (d) => `<span class="triple mono"><span class="c-acc">${hrs(d.accepted)}</span>/<span class="c-pen">${hrs(d.pending)}</span>/<span class="c-rej">${hrs(d.rejected)}</span><small>${esc(t("h"))}</small></span>`;

  function shiftText(c) {
    return c.shift ? t("Shift {n} · {start}–{end}", { n: c.shift.number, start: c.shift.start, end: c.shift.end }) : "";
  }

  /** One day in full: each camera worn, with its recordings and the reasons for rejections */
  function dayDetail(d, rows) {
    return d.cameras.map((c) => {
      const head = `<div class="cam"><span class="tile">${App.icon(c.phone ? "phone" : "camera", "sm")}</span>
        <span class="main"><b class="mono">${esc(c.camera)}</b><span>${esc([c.camera_type, shiftText(c)].filter(Boolean).join(" · "))}</span></span>
        ${triple(c)}</div>`;
      if (!c.phone) {
        return `<section class="card day-cam">${head}${App.note(c.hours === null ? t("No hours from the platform for this day yet.") : t("Hours counted by the recording platform."))}</section>`;
      }
      const mine = (rows || []).filter((r) => r.camera === c.camera);
      return `<section class="card day-cam">${head}${mine.length ? `<div class="list">${mine.map((r) => recordingRow(r, false)).join("")}</div>`
        : App.empty(t("No recordings on this camera that day."))}</section>`;
    }).join("");
  }

  function dayRow(d) {
    return `<button class="item dayrow" data-act="ent-open" data-day="${esc(d.day)}">
      <span class="main"><b>${esc(App.dateText(d.day, { short: true }))} · ${esc(d.cameras.map((c) => c.camera).join(", "))}</b></span>
      ${triple(d)}</button>`;
  }

  async function entityView() {
    if (!App.ent.day || App.ent.day > App.today) App.ent.day = App.today;
    const range = entRange();
    const data = await App.get("/entity/progress", range); // brings the camera days up to date first
    const single = App.ent.view === "day";
    const days = await App.get("/entity/days", { ...range, limit: single ? 1 : 100 });
    const worn = new Set(data.worn || []);
    App.cache.days = { days: days.days, has_more: days.has_more };
    let html = App.head(t("01 — My Progress"), t("Recording time"))
      + `<p class="muted" style="font-size:13px;margin:-6px 0 0">${esc(t("Unique ID"))} · <span class="mono">${esc(data.participant_id)}</span></p>`
      + dateBar(worn)
      + `<p class="db-caption">${App.icon("calendar", "sm")}<span>${esc(entCaption(data))}${App.ent.view === "all" ? "" : " · " + esc(t("by recording day"))}</span></p>`
      + entityHero(data);
    if (data.stale) html += App.info(t("We couldn't reach the camera records just now, so this may be a little out of date."), true);
    if (!days.days.length) {
      const none = {
        day: App.ent.day === App.today ? "You haven't worn a camera today yet. To see earlier days, choose another period above." : "You didn't wear a camera this day.",
        all: "No camera days yet. They appear here once your supervisor gives you a camera.",
      };
      html += App.info(t(none[App.ent.view] || "No camera days in this period."));
    } else if (single) {
      const d = days.days[0];
      const rows = d.cameras.some((c) => c.phone) ? (await App.get("/entity/recordings", { day: d.day })).recordings : [];
      html += App.labelRow(t("Camera you wore")) + dayDetail(d, rows);
    } else {
      const open = App.ent.showDays;
      html += `<button class="btn ghost sm daysbtn" data-act="ent-days" aria-expanded="${open}">${esc(open ? t("Hide days") : t("Days") + " ›")}</button>`;
      if (open) {
        html += `<p class="db-legend">${esc(t("Hours: accepted / pending / rejected"))}</p>`
          + `<div class="card list dayrows">${days.days.map(dayRow).join("")}</div>`;
        if (days.has_more) html += App.note(t("Showing the latest {count} days. Choose a shorter period to see the others.", { count: days.days.length }));
      }
    }
    html += App.labelRow(t("Account")) + `<div class="card" style="gap:10px">
      <div class="fact" style="border:0;padding:0"><div><span class="k">${esc(t("Unique ID"))}</span><span class="v">${esc(data.participant_id)}</span></div></div>
      <button class="btn ghost" data-act="entity-out">${esc(t("Log out"))}</button></div>`;
    html += App.note(t("Review statuses can change after every sync.") + " " + App.synced(data.synced_at));
    return html;
  }

  App.actions["entity-refresh"] = async (el) => {
    if (el.classList.contains("spin")) return;
    el.classList.add("spin");
    el.disabled = true;
    try {
      await App.post("/entity/refresh");
      App.haptic("success");
      if (location.hash.startsWith("#/progress")) await App.refresh();
      App.toast(t("Data updated"));
    } catch (e) {
      App.haptic("error");
      App.toast(App.errorText(e));
    } finally {
      // the header is drawn again by a refresh; this button may be gone
      el.classList.remove("spin");
      el.disabled = false;
    }
  };

  App.actions["entity-out"] = async () => {
    const ok = await App.sheet({
      title: t("Log out of Unique ID {id}?", { id: App.me.entity_id }),
      body: `<p class="lead">${esc(t("You can log in again any time with your ID, or choose another way."))}</p>`,
      submit: t("Log out"), danger: true,
      onSubmit: () => App.post("/entity/logout"),
    });
    if (!ok) return;
    App.me = await App.get("/me");
    App.watchSession();
    App.cache.mode = null;
    await App.render();
  };

  // ---- one phone's recordings (PRG-6): day by day, newest first. A day opens to show its recordings,
  // with the reviewer's reasons and the videos of rejected ones right there. Every day starts closed.

  const STATUS_CHIP = { accepted: ["Accepted", "ok"], pending: ["Pending", "wait"], rejected: ["Rejected", "bad"] };

  function dayName(iso) { return App.dateText(iso, { year: false }); }

  function hhmm(iso) { return App.moment(iso).slice(11); }

  function dayCard(d) {
    const open = App.cache.openDays.has(d.day);
    const part = (key, cls) => d[key].recordings
      ? `<span class="${cls}">${esc(App.dur(d[key].minutes))}</span>` : "";
    const earned = d.accepted.amount === null ? "" : App.money(d.accepted.amount);
    return `<section class="card day${open ? " open" : ""}" data-day="${esc(d.day)}">
      <button class="day-head" data-act="toggle-day" data-day="${esc(d.day)}" aria-expanded="${open}">
        <span class="main"><b>${esc(dayName(d.day))}</b>
          <span>${esc(App.dur(d.minutes))} · ${esc(App.recCount(d.recordings))}${earned ? " · " + esc(earned) : ""}</span></span>
        ${d.rejected.recordings ? App.chip(t("{count} rejected", { count: d.rejected.recordings }), "bad") : ""}
        ${App.icon("next", "sm chev")}
      </button>
      ${App.bar(d)}
      <div class="day-parts">${part("accepted", "c-acc")}${part("pending", "c-pen")}${part("rejected", "c-rej")}</div>
      <div class="day-body">${open ? dayBody(d.day) : ""}</div>
    </section>`;
  }

  /** The recordings page can be opened for rejected recordings only (from Payments) */
  function onlyStatus(q) { return q.status === "rejected" ? "rejected" : undefined; }

  function dayBody(day) {
    const rows = App.cache.dayRows[day];
    if (!rows) return `<div class="loading" aria-busy="true"></div>`;
    if (!rows.length) return App.empty(t("No recordings in this period."));
    return `<div class="list">${rows.map((r) => recordingRow(r)).join("")}</div>`;
  }

  /** UseMinute's reasons ("Title: description", one per line) in the app's language: the title, a plain
      explanation and a tip (backend/webapp/reasons.js). A reason not in the list shows as UseMinute wrote it. */
  App.rejectReasons = function (text) {
    const lines = [];
    for (const raw of String(text || "").split("\n")) {
      const line = raw.trim();
      if (!line) continue;
      if (line.startsWith("•") && lines.length) lines[lines.length - 1] += " " + line; // a list under the line above
      else lines.push(line);
    }
    const col = Math.max(0, ["en", "uz", "ru"].indexOf(App.lang)), seen = new Set();
    return lines.map((line) => {
      const key = line.split(":")[0].trim().toLowerCase(), table = window.REJECT_REASONS || {};
      const known = Object.prototype.hasOwnProperty.call(table, key) ? table[key] : null;
      if (seen.has(known ? key : line)) return "";
      seen.add(known ? key : line);
      if (!known) return `<span class="why">${esc(line)}</span>`;
      const [title, why, tip] = known[col];
      return `<span class="why"><b>${esc(title)}</b>: ${esc(why)}</span>${tip ? `<span class="tip">💡 ${esc(tip)}</span>` : ""}`;
    }).join("");
  };

  function feedback(r, withVideo = true) {
    const head = [r.verdict === "fraud" ? `<b class="c-rej">${esc(t("Fraud"))}</b>` : `<b>${esc(t("Feedback"))}</b>`];
    if (r.flagged_videos != null) head.push(esc(r.videos ? t("{flagged} of {videos} videos flagged", { flagged: r.flagged_videos, videos: r.videos }) : t("Videos flagged: {count}", { count: r.flagged_videos })));
    const reasons = App.rejectReasons(r.reason);
    return `<div class="feedback"><span>${head.join(" · ")}</span>
      ${reasons || `<span class="muted">${esc(t("UseMinute gave no reason"))}</span>`}
      ${withVideo ? `<div class="player" data-player="${esc(r.id)}"><button class="btn sm ghost" data-act="video" data-id="${esc(r.id)}">▶ ${esc(t("Watch video"))}</button></div>` : ""}</div>`;
  }

  function recordingRow(r, withVideo = true) {
    const [label, kind] = STATUS_CHIP[r.status] || ["Pending", "wait"];
    return `<div class="item col"><div style="display:flex;justify-content:space-between;align-items:center;gap:12px">
      <div class="main"><b>${esc(hhmm(r.recorded_at))} · ${esc(App.dur(r.minutes))}</b>${r.task ? `<span>${esc(r.task)}</span>` : ""}</div>
      <div class="end">${App.chip(t(label), kind)}${r.status !== "accepted" || r.amount == null ? "" : `<span class="mono muted" style="font-size:12px">${esc(App.money(r.amount))}</span>`}</div></div>
      ${r.status === "rejected" ? feedback(r, withVideo) : ""}</div>`;
  }

  function video(f, i) {
    return `<figure class="clip"><figcaption>${esc(t("Video {n}", { n: i + 1 }))} ${f.flagged ? App.chip(t("Flagged"), "bad") : ""}${f.reason ? App.rejectReasons(f.reason) : ""}</figcaption>
      <video controls playsinline preload="metadata" src="${esc(f.url)}"></video>
      <button class="linkbtn muted" data-act="open-link" data-url="${esc(f.url)}">${esc(t("Doesn't play? Open it in the browser"))}</button></figure>`;
  }

  /** UseMinute's video links expire in about an hour, so a fresh one is asked for on every tap. The
      flagged videos play right here; the others of the same recording open on request. */
  App.actions.video = async (el) => {
    const box = el.closest("[data-player]");
    el.disabled = true;
    el.textContent = t("Opening…");
    try {
      const { files } = await App.get(`/recordings/${encodeURIComponent(el.dataset.id)}/video`, { user_id: App.query().user });
      const flagged = files.filter((f) => f.flagged), shown = flagged.length ? flagged : files.slice(0, 1);
      const rest = files.filter((f) => !shown.includes(f));
      box.innerHTML = shown.map(video).join("")
        + (rest.length ? `<button class="btn sm ghost" data-act="more-videos">${esc(t("Show the other {count} videos", { count: rest.length }))}</button><div class="hidden" data-rest>${rest.map((f, i) => video(f, shown.length + i)).join("")}</div>` : "");
    } catch (e) {
      App.toast(App.errorText(e));
      el.disabled = false;
      el.textContent = "▶ " + t("Watch video");
    }
  };
  App.actions["more-videos"] = (el) => { el.nextElementSibling.classList.remove("hidden"); el.remove(); };

  App.actions["toggle-day"] = async (el) => {
    const day = el.dataset.day, card = el.closest(".day"), body = card.querySelector(".day-body");
    const open = !App.cache.openDays.has(day);
    open ? App.cache.openDays.add(day) : App.cache.openDays.delete(day);
    card.classList.toggle("open", open);
    el.setAttribute("aria-expanded", open);
    if (!open) { body.innerHTML = ""; return; }
    body.innerHTML = dayBody(day);
    if (App.cache.dayRows[day]) return;
    try {
      const q = App.query();
      const data = await App.get("/recordings", { email: q.email, user_id: q.user, start: day, end: day, status: onlyStatus(q), limit: 200 });
      App.cache.dayRows[day] = data.recordings;
      if (App.cache.openDays.has(day)) body.innerHTML = dayBody(day);
    } catch (e) { App.toast(App.errorText(e)); body.innerHTML = ""; }
  };

  App.page("progress/phone", {
    section: "progress",
    back: (p, q) => (q.user ? `#/payments/worker/${q.user}` : q.from === "money" ? "#/payments/money" : "#/progress"),
    async render(p, q) {
      // A card in Payments shows all-time figures, so its link opens the days of all time: once, on
      // arriving. After that the period buttons decide, as everywhere
      if (App.arrived && q.period === "all") setPeriod("all");
      currentPeriod();
      const only = onlyStatus(q);
      const key = JSON.stringify([q.email, q.user, App.period.start, App.period.end, only]);
      {  // fresh on every visit, with every day closed
        const data = await App.get("/recordings/days", { email: q.email, user_id: q.user, start: App.period.start, end: App.period.end, status: only, limit: 30 });
        App.cache.days = { key, days: data.days, has_more: data.has_more, synced_at: data.synced_at };
        App.cache.openDays = new Set(); // every day starts closed: the worker opens the one they want
        App.cache.dayRows = {};
      }
      const c = App.cache.days;
      let html = App.head(t("Recordings"), t("By day")) + `<p class="mono muted ellipsis" style="font-size:13px;margin:-6px 0 0">${esc(q.email || "")}</p>` + App.periodChips();
      if (only) { // "See rejected recordings and reasons": the days with a rejection, and in each only those
        const all = Object.entries(q).filter(([k, v]) => k !== "status" && k !== "period" && v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
        html += `<div style="display:flex;justify-content:space-between;align-items:center;gap:12px">${App.chip(t("Rejected recordings only"), "bad")}
          <a class="linkbtn" style="font-size:13px;text-decoration:underline" href="#/progress/phone?${esc(all)}">${esc(t("Show all recordings"))}</a></div>`;
      }
      html += c.days.length ? c.days.map(dayCard).join("") : App.empty(only ? t("No rejected recordings in this period.") : t("No recordings in this period."));
      if (c.has_more) html += `<button class="btn ghost" data-act="more-days">${esc(t("Show more"))}</button>`;
      html += App.note(t("Review statuses can change after every sync.") + " " + App.synced(c.synced_at));
      return html;
    },
  });
  App.actions["more-days"] = async (el) => {
    el.disabled = true;
    const q = App.query(), c = App.cache.days;
    try {
      const data = await App.get("/recordings/days", { email: q.email, user_id: q.user, start: App.period.start, end: App.period.end, status: onlyStatus(q), limit: 30, offset: c.days.length });
      c.days = c.days.concat(data.days);
      c.has_more = data.has_more;
      el.insertAdjacentHTML("beforebegin", data.days.map(dayCard).join(""));
      if (!c.has_more) el.remove(); else el.disabled = false;
    } catch (e) { App.toast(App.errorText(e)); el.disabled = false; }
  };
})();
