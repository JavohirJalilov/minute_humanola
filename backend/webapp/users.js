/* Users (section 6, Admins): the Workers, Staff and Admins lists, a person's profile and what can be changed
   there. The server checks every action again (ROLE-5); buttons only appear when it says they are allowed. */
(function () {
  "use strict";
  const { t, esc } = App;

  // Everyone is in one list, by their role; Super Admins are with the Admins
  const TABS = [["workers", "Workers · {count}"], ["staff", "Staff · {count}"], ["admins", "Admins · {count}"]];
  // How a worker signed in: with their UseMinute email, a Unique ID, or only the phone number they registered with
  const METHODS = [["email", "Email"], ["id", "Unique ID"], ["phone", "Phone number"]];
  const FILTERS = [["switch", "Email switch"], ["not_linked", "Not linked"], ["no_staff", "No staff"], ["owed", "Owed money"], ["blocked", "Blocked"]];
  const known = (list, key) => (list.some(([k]) => k === key) ? key : "");

  function listQuery() {
    const q = App.query();
    return { tab: known(TABS, q.tab) || "workers", method: known(METHODS, q.method), filter: known(FILTERS, q.filter) };
  }
  /** The list's address with some of tab, method and filter changed; another tab starts without filters */
  function listHref(change) {
    const now = listQuery(), to = change.tab && change.tab !== now.tab ? { tab: change.tab } : { ...now, ...change };
    const parts = [to.tab !== "workers" ? "tab=" + to.tab : "", to.method ? "method=" + to.method : "", to.filter ? "filter=" + to.filter : ""].filter(Boolean);
    return "#/users" + (parts.length ? "?" + parts.join("&") : "");
  }
  const tabLabel = (key, count) => t(TABS.find(([k]) => k === key)[1], { count });

  /** A person in a list. `of`: the staff member whose profile lists them, so the row doesn't name that person
      again and the worker's profile goes back there. */
  function row(r, of) {
    // how they signed in, on its own line: beside the phone number it breaks in the middle on a narrow screen
    const how = [r.phone_id ? t("Company phone {id}", { id: r.phone_id }) : r.linked ? t("Email") : "", r.entity_id ? `${t("Unique ID")} ${r.entity_id}` : ""].filter(Boolean).join(" · ");
    const flags = [r.switch ? App.chip(t("Email switch"), "wait") : "", r.not_linked ? App.chip(t("Not linked"), "wait") : "", r.no_staff ? App.chip(t("No staff"), "wait") : "", r.blocked ? App.chip(t("Blocked"), "bad") : ""].join("");
    const money = r.overpaid ? t("Overpaid {amount}", { amount: App.money(r.overpaid) }) : r.remaining ? t("Owed {amount}", { amount: App.money(r.remaining) }) : "";
    const own = [money, r.staff && !of ? t("Staff: {name}", { name: r.staff.name }) : ""].filter(Boolean).join(" · ");
    // Staff, and Admins who have workers: the workers they answer for, and what those are still owed
    const led = r.team && (r.role === "staff" || r.team.workers > 0);
    const team = led ? t("{workers} workers · {phones} phones", { workers: r.team.workers, phones: r.team.phones }) : "";
    return `<a class="item" href="#/users/${r.id}${of ? "?from=user-" + of : ""}"><div style="display:flex;gap:12px;align-items:center;min-width:0;flex:1">
        <div class="avatar" aria-hidden="true">${esc(App.initials(r.name))}</div>
        <div class="main"><b>${esc(r.name)} ${App.roleBadge(r.role)}</b><span class="mono">${esc(r.phone_masked)}</span>
          ${how ? `<span class="mono">${esc(how)}</span>` : ""}${team ? `<span>${esc(team)}</span>` : ""}${own ? `<span>${esc(own)}</span>` : ""}</div></div>
      <div class="end">${led ? `<span class="mono" style="font-size:12px">${esc(App.money(r.team.remaining))}</span>` : ""}${flags}</div></a>`;
  }
  function rows(d) {
    let html = d.rows.length ? `<div class="list">${d.rows.map((r) => row(r)).join("")}</div>` : App.empty(t("Nobody matches."));
    if (d.total > d.rows.length) html += `<button class="btn ghost" data-act="more-users">${esc(t("Show more ({count} left)", { count: d.total - d.rows.length }))}</button>`;
    // A search looks in this list only: say where else the name was found
    const also = d.found ? TABS.filter(([k]) => k !== d.tab && d.found[k]) : [];
    if (also.length) {
      html += `<p class="note">${esc(t("Also found in:"))} ${also.map(([k]) => `<a class="linkbtn" href="${listHref({ tab: k })}">${esc(tabLabel(k, d.found[k]))}</a>`).join(" · ")}</p>`;
    }
    return html;
  }
  async function load(q, offset = 0) {
    return App.get("/users", { ...listQuery(), q, offset, limit: 100 });
  }
  const pills = (list, counts, name, chosen) => `<div class="scroll-x">${list.map(([k, label]) => {
    const on = chosen === k;
    return `<a class="pill" style="display:inline-flex;align-items:center;text-decoration:none" href="${listHref({ [name]: on ? "" : k })}" aria-pressed="${on}">${esc(t(label))} · ${counts[k]}</a>`;
  }).join("")}</div>`;

  App.page("users", {
    section: "users",
    async render() {
      const { tab, method, filter } = listQuery();
      const q = App.cache.usersQ || "";
      const d = await load(q);
      App.cache.users = d;
      App.cache.usersList = listHref({}); // where a profile's Back returns to
      // APP-3: Settings opens from the gear at the top of Users
      let html = App.head(t("03 — Users"), t("People"), `<a class="iconbtn" href="#/settings" aria-label="${esc(t("Settings"))}">${App.icon("gear", "sm")}</a>`);
      html += App.tabs(TABS.map(([key]) => ({ key, href: listHref({ tab: key }), label: tabLabel(key, d.counts[key]) })), tab);
      html += `<label class="search">${App.icon("search", "sm")}<input type="search" data-search="users" value="${esc(q)}"
        placeholder="${esc(t("Name, phone, email or Unique ID"))}" aria-label="${esc(t("Search people"))}"></label>`;
      if (tab === "workers") {
        html += `<div class="filters"><span class="eyebrow">${esc(t("Signed in with"))}</span>${pills(METHODS, d.methods, "method", method)}</div>`;
        html += `<div class="filters"><span class="eyebrow">${esc(t("Needs attention"))}</span>${pills(FILTERS, d.filters, "filter", filter)}</div>`;
      }
      html += `<div id="results" style="display:flex;flex-direction:column;gap:10px">${rows(d)}</div>`;
      html += App.note(App.synced(d.synced_at));
      return html;
    },
    mount(main) {
      App.mountSearch(main, "users", async (q) => { const d = await load(q); App.cache.users = d; return rows(d); });
    },
  });
  App.actions["more-users"] = async (el) => {
    el.disabled = true;
    try {
      const d = App.cache.users;
      const next = await load(App.cache.usersQ || "", d.rows.length);
      d.rows = d.rows.concat(next.rows);
      document.getElementById("results").innerHTML = rows(d);
    } catch (e) { App.toast(App.errorText(e)); el.disabled = false; }
  };

  // ---- a person's profile (USR-7, USR-8)

  App.page("users/:id", {
    section: "users",
    // opened from a staff member's workers: back to that staff member; otherwise to the list as it was
    back: (p, q) => (q.from && /^user-\d+$/.test(q.from) ? `#/users/${q.from.slice(5)}` : App.cache.usersList || "#/users"),
    async render(p) {
      const d = await App.get(`/users/${p.id}`);
      App.cache.profile = d;
      const u = d.user, a = d.actions, s = d.summary;
      let html = App.head(App.roleName(u.role), u.name, `<div class="chips">${u.blocked ? App.chip(t("Blocked"), "bad") : ""}</div>`);
      html += `<div class="card"><dl class="kv">
        <dt>${esc(t("Phone"))}</dt><dd><a href="tel:${esc(u.phone)}" class="mono">${esc(App.phone(u.phone))}</a><br><small class="muted">${esc(t(u.phone_verified ? "Shared through Telegram" : "Typed by hand, not verified"))}</small></dd>
        <dt>${esc(t("Telegram"))}</dt><dd>${u.username ? `<a href="https://t.me/${esc(u.username)}" target="_blank" rel="noopener">@${esc(u.username)}</a>` : `<span class="muted">${esc(t("no username"))}</span>`}</dd>
        <dt>${esc(t("Registered"))}</dt><dd>${esc(App.moment(u.registered_at))}</dd>
        <dt>${esc(t("Role"))}</dt><dd>${esc(App.roleName(u.role))}</dd>
        <dt>${esc(t("UseMinute email"))}</dt><dd>${d.email ? `<span class="mono">${esc(d.email)}</span>${d.account_active === false ? " " + App.chip(t("Off on UseMinute"), "bad") : ""}<br><small class="muted">${esc(t("linked {date}", { date: App.moment(d.linked_at) }))}</small>` : `<span class="muted">${esc(t("Not linked"))}</span>`}</dd>
        ${d.phone_id ? `<dt>${esc(t("Company phone"))}</dt><dd><span class="mono">${esc(d.phone_id)}</span><br><small class="muted">${esc(t("linked by its QR code"))}</small></dd>` : ""}
        ${d.entity_id ? `<dt>${esc(t("Unique ID"))}</dt><dd><span class="mono">${esc(d.entity_id)}</span> ${App.chip(t("Company worker"), "n")}<br><small class="muted">${esc(t("logged in {date}", { date: App.moment(d.entity_linked_at) }))}</small></dd>` : ""}
        ${d.entity_last ? `<dt>${esc(t("Unique ID"))}</dt><dd><span class="mono">${esc(d.entity_last.id)}</span> ${App.chip(t("Company worker"), "n")}<br><small class="muted">${esc(t("last logged in {date}", { date: App.moment(d.entity_last.linked_at) }))}</small></dd>` : ""}
        <dt>${esc(t("Staff member"))}</dt><dd>${d.staff ? esc(d.staff.name) : `<span class="${(d.entity_id || d.entity_last) && !d.email ? "muted" : "c-pen"}">${esc(t("No staff assigned"))}</span>`}</dd>
        ${d.workers ? `<dt>${esc(t("Workers"))}</dt><dd>${d.workers}</dd>` : ""}
      </dl></div>`;
      // a waiting request to log out of the UseMinute email comes first: it is what the Admin came for
      const r = d.switch_request;
      if (r) {
        html += `<div class="card warn" style="gap:10px"><b style="font-size:15px">${esc(t("Wants to switch email"))}</b>
          <p class="lead" style="font-size:14px;margin:0">${esc(t("{name} asked on {date} to log out of {email} and link another UseMinute email.", { name: u.name, date: App.moment(r.created_at), email: r.email }))}</p>
          ${r.reason ? `<p class="muted" style="font-size:13px;margin:0">“${esc(r.reason)}”</p>` : ""}
          ${a.decide_switch ? `<div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn sm" data-act="approve-switch">${esc(t("Approve"))}</button>
            <button class="btn sm danger" data-act="decline-switch">${esc(t("Decline"))}</button></div>` : ""}</div>`;
      }
      // Staff, and anyone else with workers: the workers they answer for, each opening that worker's profile
      if (d.team.length || u.role === "staff") {
        html += App.labelRow(t("Their workers"), String(d.team.length));
        html += d.team.length ? `<div class="list">${d.team.map((r) => row(r, u.id)).join("")}</div>` : App.empty(t("No workers are assigned."));
        html += App.labelRow(t("Their own earnings"));
      }
      // the money summary from section 8
      html += `<section class="hero"><div class="row"><span class="k">${esc(t(s.overpaid ? "Overpaid" : "Remaining"))}</span></div>
        <span class="big">${esc(App.num(s.overpaid || s.remaining))} <small>${esc(App.currency())}</small></span>
        <div class="cells">${App.cell(t("Earned"), App.money(s.earned, false))}${App.cell(t("Paid"), App.num(s.paid))}
          ${App.timeCell(t("Pending review"), s.minutes.pending, "pen")}${App.timeCell(t("Rejected"), s.minutes.rejected, "rej")}</div></section>`;
      if (d.email || s.paid || s.awaiting) html += `<a class="btn ghost" href="#/payments/worker/${u.id}?from=user-${u.id}">${esc(t("Phone and payment history"))}</a>`;

      const buttons = [];
      const b = (act, label, kind = "ghost") => buttons.push(`<button class="btn ${kind}" data-act="${act}">${esc(t(label))}</button>`);
      if (a.assign_staff) b("assign-staff", d.staff ? "Change staff" : "Assign to staff");
      if (a.make_staff) b("role-staff", "Make Staff");
      if (a.remove_staff) b("role-worker", "Remove Staff");
      if (a.make_admin) b("role-admin", "Make Admin");
      if (a.remove_admin) b("role-staff-from-admin", "Remove Admin");
      if (a.edit) b("edit-user", "Edit name or phone");
      if (a.unlink) b("unlink", "Unlink email", "danger");
      if (a.entity_logout) b("entity-logout", "Log out of Unique ID", "danger");
      if (a.block) b("block", u.blocked ? "Unblock" : "Block", u.blocked ? "ghost" : "danger");
      if (buttons.length) html += App.labelRow(t("Actions")) + `<div style="display:flex;flex-direction:column;gap:8px">${buttons.join("")}</div>`;
      return html;
    },
  });

  const profile = () => App.cache.profile;
  async function done(text) { App.toast(text); App.haptic("success"); await App.refresh(); }

  // USR-9: every role change asks for confirmation; the person is told by the bot
  async function changeRole(role, title, text) {
    const u = profile().user;
    const ok = await App.sheet({
      title: t(title, { name: u.name }), body: `<p class="lead">${esc(t(text))}</p>`, submit: t("Confirm"),
      onSubmit: async () => {
        try {
          return await App.post(`/users/${u.id}/role`, { role });
        } catch (e) {
          if (e.code !== "has_workers") throw e;
          return moveThenDemote(u, e.params.count);
        }
      },
    });
    if (ok) await done(t("Role changed. {name} has been told.", { name: u.name }));
  }
  /** USR-14: refused while they have workers, unless all move to another staff member in the same step */
  async function moveThenDemote(u, count) {
    const options = (await App.get("/staff-options")).staff.filter((x) => x.id !== u.id);
    if (!options.length) throw new App.ApiError(409, { message: "There is no other staff member to move the workers to." });
    document.getElementById("sheet-root").innerHTML = "";
    return App.sheet({
      title: t("Move {count} workers first", { count }),
      body: `<p class="lead">${esc(t("{name} still has workers. Choose who takes all of them, then the Staff role is removed.", { name: u.name }))}</p>
        <label class="field"><span>${esc(t("Move all workers to"))}</span><select class="input" name="to">${options.map((o) => `<option value="${o.id}">${esc(o.name)}</option>`).join("")}</select></label>`,
      submit: t("Move and remove Staff"),
      onSubmit: (f) => App.post(`/users/${u.id}/role`, { role: "worker", move_workers_to: Number(f.to.value) }),
    });
  }
  App.actions["role-staff"] = () => changeRole("staff", "Make {name} Staff?", "They can pay the workers assigned to them and receive funding.");
  App.actions["role-worker"] = () => changeRole("worker", "Remove Staff from {name}?", "They become a Worker again. Payments they made stay in history.");
  App.actions["role-admin"] = () => changeRole("admin", "Make {name} Admin?", "They can fund staff and manage people and settings.");
  App.actions["role-staff-from-admin"] = () => changeRole("staff", "Remove Admin from {name}?", "They become Staff.");

  App.actions["assign-staff"] = async () => {
    const d = profile(), u = d.user;
    const options = (await App.get("/staff-options")).staff.filter((x) => x.id !== u.id); // USR-15
    const ok = await App.sheet({
      title: t("Responsible staff member"),
      body: `<p class="lead">${esc(t("They pay {name}. Payments already made stay with whoever made them.", { name: u.name }))}</p>
        <label class="field"><span>${esc(t("Staff member"))}</span><select class="input" name="staff">
          <option value="">${esc(t("No staff member"))}</option>
          ${options.map((o) => `<option value="${o.id}" ${d.staff && d.staff.id === o.id ? "selected" : ""}>${esc(o.name)}</option>`).join("")}</select></label>`,
      onSubmit: (f) => App.post(`/users/${u.id}/staff`, { staff_id: f.staff.value ? Number(f.staff.value) : null }),
    });
    if (ok) await done(t("Saved. Both have been told."));
  };

  App.actions.block = async () => {
    const u = profile().user, blocking = !u.blocked;
    const ok = await App.sheet({
      title: t(blocking ? "Block {name}?" : "Unblock {name}?", { name: u.name }),
      body: `<p class="lead">${esc(t(blocking ? "They can no longer open the app or answer payments. Their data and history are kept." : "They can open the app again."))}</p>`,
      submit: t(blocking ? "Block" : "Unblock"), danger: blocking,
      onSubmit: () => App.post(`/users/${u.id}/block`, { blocked: blocking }),
    });
    if (ok) await done(t(blocking ? "Blocked" : "Access restored"));
  };

  App.actions["edit-user"] = async () => {
    const u = profile().user;
    const ok = await App.sheet({
      title: t("Edit name or phone"),
      body: `<label class="field"><span>${esc(t("Full name"))}</span><input class="input" name="name" value="${esc(u.name)}" maxlength="128" required></label>
        <label class="field"><span>${esc(t("Phone"))}</span><input class="input" name="phone" type="tel" value="${esc(u.phone)}" required>
        <small>${esc(t("A changed number is marked as typed by hand."))}</small></label>`,
      onSubmit: (f) => {
        const body = {};
        if (f.name.value.trim() !== u.name) body.full_name = f.name.value;
        if (f.phone.value.trim() !== u.phone) body.phone = f.phone.value;
        return Object.keys(body).length ? App.api("PATCH", `/users/${u.id}`, body) : true;
      },
    });
    if (ok) await done(t("Saved"));
  };

  App.actions["approve-switch"] = async () => {
    const d = profile();
    const ok = await App.sheet({
      title: t("Approve the switch?"),
      body: `<p class="lead">${esc(t("{email} is unlinked from {name}. Recordings already counted stay in their earnings. They then enter a new email and confirm it with a code.", { email: d.switch_request.email, name: d.user.name }))}</p>`,
      submit: t("Approve"),
      onSubmit: () => App.post(`/users/${d.user.id}/switch-request`, { approve: true }),
    });
    if (ok) await done(t("Approved. {name} has been told.", { name: d.user.name }));
  };
  App.actions["decline-switch"] = async () => {
    const d = profile();
    const ok = await App.sheet({
      title: t("Decline the switch?"),
      body: `<p class="lead">${esc(t("{name} stays linked to {email}.", { email: d.switch_request.email, name: d.user.name }))}</p>`,
      submit: t("Decline"), danger: true,
      onSubmit: () => App.post(`/users/${d.user.id}/switch-request`, { approve: false }),
    });
    if (ok) await done(t("Declined. {name} has been told.", { name: d.user.name }));
  };

  App.actions.unlink = async () => {
    const d = profile();
    const ok = await App.sheet({
      title: t("Unlink {email}?", { email: d.email }),
      body: `<p class="lead">${esc(t("The worker can then link another email. What happens to the recordings already counted?"))}</p>
        <div class="list"><label class="item check"><input type="radio" name="keep" value="1" checked><span><b>${esc(t("Keep them in their earnings"))}</b><br>
          <span class="muted">${esc(t("The UseMinute account was blocked or replaced."))}</span></span></label>
        <label class="item check"><input type="radio" name="keep" value="0"><span><b>${esc(t("Remove them from their earnings"))}</b><br>
          <span class="muted">${esc(t("The email was linked to the wrong person."))}</span></span></label></div>`,
      submit: t("Unlink"), danger: true,
      onSubmit: (f) => App.post(`/users/${d.user.id}/unlink`, { keep_recordings: f.keep.value === "1" }),
    });
    if (ok) await done(t("Unlinked"));
  };
  App.actions["entity-logout"] = async () => {
    const d = App.cache.profile;
    const ok = await App.sheet({
      title: t("Log {name} out of Unique ID {id}?", { name: d.user.name, id: d.entity_id }),
      body: `<p class="lead">${esc(t("The ID becomes free, so its owner can log in with it. {name} can log in again with their own ID or email.", { name: d.user.name }))}</p>`,
      submit: t("Log out"), danger: true,
      onSubmit: () => App.post(`/users/${d.user.id}/entity-logout`),
    });
    if (ok) await done(t("Logged out"));
  };
})();
