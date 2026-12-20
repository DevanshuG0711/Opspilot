"use strict";
// OpsPilot web page (R3c). Everything shown here comes from incidents, logs and LLM reports,
// and anyone who can send a request to the app can influence log text (it may contain
// "<script>"). So text only ever reaches the page through textContent, never innerHTML.
// The sign-in token lives only in memory: closing or reloading the tab signs you out.

let token = null;
let me = null;

const $ = (id) => document.getElementById(id);

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function when(iso) {
  return iso ? iso.replace("T", " ").slice(0, 19) : "-";
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = "Bearer " + token;
  const response = await fetch(path, { ...options, headers });
  const body = await response.json().catch(() => ({}));
  if (response.status === 401 && token) {
    signOut("Your sign-in expired. Please sign in again.");
  }
  if (!response.ok) {
    // FastAPI sends a list of problems for a malformed body, a sentence otherwise
    const detail = typeof body.detail === "string" ? body.detail : response.statusText;
    throw new Error(detail || "request failed");
  }
  return body;
}

function signOut(message) {
  token = null;
  me = null;
  $("app").hidden = true;
  $("who").hidden = true;
  $("login").hidden = false;
  $("login-error").textContent = message || "";
}

$("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-error").textContent = "";
  try {
    const result = await api("/api/login", {
      method: "POST",
      body: JSON.stringify({ username: $("username").value, password: $("password").value }),
    });
    token = result.access_token;
    me = result;
    $("password").value = "";
    $("login").hidden = true;
    $("app").hidden = false;
    $("who").hidden = false;
    $("who-name").textContent = `${me.username} (${me.role})`;
    await loadList();
    const wanted = decodeURIComponent(location.hash.slice(1));
    if (wanted) await openIncident(wanted); // the link in the email points here
  } catch (error) {
    $("login-error").textContent = error.message;
  }
});

$("sign-out").addEventListener("click", () => signOut());
$("refresh").addEventListener("click", () => loadList());

async function loadList() {
  const items = await api("/api/incidents");
  const rows = $("incidents");
  rows.replaceChildren();
  $("empty").hidden = items.length > 0;
  for (const item of items) {
    const row = el("tr");
    row.append(
      el("td", item.id),
      el("td", item.status),
      el("td", item.services.join(", ")),
      el("td", item.stage),
      el("td", when(item.opened_at)),
    );
    row.addEventListener("click", () => openIncident(item.id));
    rows.append(row);
  }
}

function section(title) {
  const box = el("div");
  box.append(el("h3", title));
  return box;
}

function list(items) {
  const ul = el("ul");
  for (const item of items) ul.append(el("li", item));
  return ul;
}

function facts(pairs) {
  const dl = el("dl");
  for (const [term, value] of pairs) {
    if (value === undefined || value === null || value === "") continue;
    dl.append(el("dt", term), el("dd", value));
  }
  return dl;
}

async function openIncident(id) {
  let d;
  try {
    d = await api("/api/incidents/" + encodeURIComponent(id));
  } catch (error) {
    $("detail").hidden = false;
    $("detail").replaceChildren(el("p", error.message, "error"));
    return;
  }
  history.replaceState(null, "", "#" + encodeURIComponent(d.id));
  const box = $("detail");
  box.hidden = false;
  box.replaceChildren(el("h2", `Incident ${d.id}`));
  box.append(
    facts([
      ["Status", d.status],
      ["Services", d.services.join(", ")],
      ["Where it is", d.stage],
      ["First failure", when(d.first_seen)],
      ["Last failure", when(d.last_seen)],
    ]),
  );

  const symptoms = section("What users felt");
  symptoms.append(list(d.symptoms));
  box.append(symptoms);

  const inv = d.investigation;
  if (inv && inv.report) {
    const r = inv.report;
    const a = r.action;
    const report = section("OpsPilot's report");
    report.append(
      facts([
        ["Root cause", r.root_cause_service],
        ["Proposed action", `${a.type} ${a.service}${a.to_version ? " to " + a.to_version : ""}`],
        ["Why", a.reason],
        ["Safety gate", inv.decision ? `${inv.decision.status} ${inv.decision.reasons.join("; ")}` : ""],
      ]),
      el("h4", "Evidence"),
      list(r.evidence),
    );
    // R5: the code specialist's verdict (reports from before R5 do not have these fields)
    if (r.cause_class && r.cause_class !== "unknown") {
      report.append(
        el("h4", "Code"),
        facts([
          ["Cause class", r.cause_class],
          ["Code must change", typeof r.change_code === "boolean" ? (r.change_code ? "yes" : "no") : ""],
        ]),
      );
      const places = (r.code_locations || []).map(
        (c) => `${c.service} ${c.file}:${c.line}${c.reason ? " - " + c.reason : ""}`,
      );
      if (places.length) report.append(list(places));
    }
    const details = el("details");
    details.append(el("summary", "Full reasoning"), el("pre", inv.answer));
    report.append(details);
    box.append(report);
  } else {
    box.append(el("p", "No report yet: the investigation has not finished.", "note"));
  }

  if (d.decisions.length) {
    box.append(decisionForm(d.id, d.decisions, "decision", "Your decision"));
  } else if (inv && inv.waiting_for_approval) {
    box.append(el("p", "Waiting for an approver's decision.", "note"));
  }
  if (inv && inv.approval) {
    const done = section("Decision");
    const ap = inv.approval;
    done.append(
      facts([
        ["Decision", ap.approved ? "approved" : "rejected"],
        ["By", ap.by],
        ["At", when(ap.at)],
        ["Comment", ap.comment],
      ]),
    );
    if (inv.execution) {
      const ex = inv.execution;
      done.append(
        facts([
          ["Executed", ex.status],
          ["Detail", ex.detail],
          ["Verified", String(ex.verified)],
          ["Check", ex.verification],
        ]),
      );
    }
    box.append(done);
  }

  if (d.fix) box.append(fixSection(d));
  if (d.postmortem) box.append(postmortemSection(d.postmortem));

  const signals = section("Everything seen on these services");
  const table = el("table");
  const head = el("tr");
  head.append(el("th", "Service"), el("th", "Signal"), el("th", "What"), el("th", "Count"), el("th", "Triage"));
  table.append(head);
  for (const p of d.problems) {
    const row = el("tr", null, p.decision === "page" ? "page" : "");
    row.append(el("td", p.service), el("td", p.kind), el("td", p.signature), el("td", p.count), el("td", p.decision));
    table.append(row);
  }
  signals.append(table);
  box.append(signals);
}

// R6e: the code fix OpsPilot wrote (thread <incident>-fix). Diff and test are shown as plain
// text in <pre> (textContent), never rendered: they were written by an LLM.
const PR_URL = /^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/pull\/\d+$/;

function fixSection(d) {
  const f = d.fix;
  const box = section("Code fix");
  const repro = f.repro || {};
  const fix = f.fix || {};
  box.append(
    facts([
      ["Reproduced", repro.accepted ? "yes: a new test fails on the running release" : "no"],
      ["Fix", fix.accepted ? "yes: the new test and every existing test pass" : fix.service ? "no passing fix" : ""],
      ["Service", fix.service || repro.service],
      ["Release", fix.version || repro.version],
      ["Tests passed", fix.run ? fix.run.passed : ""],
    ]),
  );
  if (fix.explanation) box.append(el("h4", "What the fix does"), el("p", fix.explanation));
  if (fix.diff && fix.diff.length) box.append(el("h4", "Diff"), el("pre", fix.diff.join("\n"), "diff"));
  if (repro.test) {
    const details = el("details");
    details.append(el("summary", "The test that reproduces it"), el("pre", repro.test.content));
    box.append(details);
  }
  if (d.fix_decisions && d.fix_decisions.length) {
    box.append(decisionForm(d.id, d.fix_decisions, "fix/decision", "Your decision on the code fix"));
  } else if (f.waiting_for_approval) {
    box.append(el("p", "Waiting for an approver's decision on the fix.", "note"));
  }
  if (f.approval) {
    box.append(
      facts([
        ["Decision", f.approval.approved ? f.approval.decision : "rejected"],
        ["By", f.approval.by],
        ["At", when(f.approval.at)],
      ]),
    );
  }
  const loop = d.fix_loop;
  if (loop) {
    box.append(
      el("h4", "After the pull request"),
      facts([
        ["Stage", loop.stage],
        ["Detail", loop.detail],
        ["Fixed release", loop.fixed_version],
        ["Deployed", loop.deployed_at ? when(loop.deployed_at) : ""],
        ["Checked", when(loop.checked_at)],
      ]),
    );
  }
  const pr = f.pull_request;
  if (pr) {
    if (pr.url && PR_URL.test(pr.url)) {
      const link = el("a", `Pull request #${pr.number}${pr.draft ? " (draft)" : ""}`);
      link.href = pr.url;
      link.rel = "noopener noreferrer";
      link.target = "_blank";
      box.append(link);
    } else if (pr.status) {
      box.append(el("p", `Pull request: ${pr.status} ${pr.detail || ""}`, "note"));
    }
  }
  return box;
}

// R7b: postmortem keeps record-derived facts separate from the clearly labeled AI explanation.
// All text goes through textContent (never innerHTML).
function postmortemSection(pm) {
  const box = section("Postmortem");
  const f = pm.facts || {};
  const min = (v) => (typeof v === "number" ? `${v.toFixed(1)} min` : "-");
  box.append(
    el("h4", "Facts (from OpsPilot records)"),
    facts([
      ["Generated", when(pm.generated_at)],
      ["Time to detect", min(f.time_to_detect_minutes)],
      ["Time to approval", min(f.time_to_approval_minutes)],
      ["Time to recovery", min(f.time_to_recovery_minutes)],
      ["Total duration", min(f.duration_minutes)],
      ["Root cause", f.root_cause_service || "-"],
      ["Cause class", f.cause_class || "-"],
    ]),
  );
  if (Array.isArray(f.timeline) && f.timeline.length) {
    box.append(
      el("h4", "Timeline"),
      list(f.timeline.map((e) => `${when(e.at)} [${e.source}] ${e.label}${e.detail ? " - " + e.detail : ""}`)),
    );
  }
  box.append(el("h4", "Explanation (AI-generated)"));
  box.append(el("p", pm.narrative_note || "", "note"));
  if (pm.narrative) {
    const n = pm.narrative;
    box.append(
      facts([
        ["Model", pm.narrative_model || "-"],
        ["Summary", n.summary],
        ["What happened", n.what_happened],
        ["Why it happened", n.why_it_happened],
        ["How it was fixed", n.how_it_was_fixed],
      ]),
    );
    if (Array.isArray(n.follow_ups) && n.follow_ups.length) {
      box.append(el("h4", "Follow-ups"), list(n.follow_ups));
    }
  }
  return box;
}

function decisionForm(id, choices, path, title) {
  const form = el("div", null, "decide");
  form.append(el("strong", title));
  const comment = el("textarea");
  comment.maxLength = 500;
  comment.placeholder = "Comment (optional)";
  const status = el("p", "", "note");
  const buttons = el("div", null, "buttons");
  for (const choice of choices) {
    const button = el("button", choice.replace("_", " & "), choice);
    button.type = "button";
    button.addEventListener("click", async () => {
      if (!confirm(`${choice} for incident ${id}?`)) return;
      for (const b of buttons.children) b.disabled = true;
      try {
        const result = await api(`/api/incidents/${encodeURIComponent(id)}/${path}`, {
          method: "POST",
          body: JSON.stringify({ decision: choice, comment: comment.value }),
        });
        status.textContent = `Recorded: ${result.decision} by ${result.by}. A worker carries it out; refresh in a few seconds.`;
      } catch (error) {
        status.textContent = error.message;
        for (const b of buttons.children) b.disabled = false;
      }
    });
    buttons.append(button);
  }
  form.append(comment, buttons, status);
  return form;
}
