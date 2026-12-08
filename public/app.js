/* Veridian Bank Frontend Application */

const state = {
  dashboard: null,
  activeTab: "overview",
  moveMode: "transfer",
  transferScope: "internal",
  revealedAccounts: new Set(),
  revealedCards: new Set(),
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function formatMoney(cents) {
  const value = (cents || 0) / 100;
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(value);
}

function parseDollarsToCents(raw) {
  const num = Number.parseFloat(raw);
  if (!Number.isFinite(num) || num <= 0) return null;
  return Math.round(num * 100);
}

function formatDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML;
}

function showToast(message, isError = false) {
  const container = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast${isError ? " error" : ""}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

/* ===================== LANDING CALCULATOR ===================== */
function updateYieldCalculator() {
  const initialEl = $("#calc-initial");
  if (!initialEl) return;

  const initial = Number($("#calc-initial").value);
  const monthly = Number($("#calc-monthly").value);
  const years = Number($("#calc-years").value);

  $("#calc-initial-val").textContent = `$${initial.toLocaleString("en-US")}`;
  $("#calc-monthly-val").textContent = `$${monthly.toLocaleString("en-US")}`;
  $("#calc-years-val").textContent = `${years} Year${years > 1 ? "s" : ""}`;

  const months = years * 12;
  const simulate = (apy) => {
    const r = Math.pow(1 + apy, 1 / 12) - 1;
    let bal = initial;
    for (let i = 0; i < months; i++) {
      bal = bal * (1 + r) + monthly;
    }
    return Math.round(bal);
  };

  const principal = initial + monthly * months;
  const veridianTotal = simulate(0.0465);
  const legacyTotal = simulate(0.0045);

  $("#calc-veridian-total").textContent = `$${veridianTotal.toLocaleString("en-US")}`;
  $("#calc-veridian-interest").textContent = `+$${(veridianTotal - principal).toLocaleString("en-US")}`;
  $("#calc-legacy-total").textContent = `$${legacyTotal.toLocaleString("en-US")}`;
  $("#calc-legacy-interest").textContent = `+$${(legacyTotal - principal).toLocaleString("en-US")}`;
  $("#calc-diff").textContent = `+$${(veridianTotal - legacyTotal).toLocaleString("en-US")} more earned`;

  const ratio = Math.max(15, Math.round((legacyTotal / Math.max(veridianTotal, 1)) * 100));
  $("#calc-bar-veridian").style.width = "100%";
  $("#calc-bar-legacy").style.width = `${ratio}%`;
}

/* ===================== AUTHENTICATION ===================== */
function openAuthModal(tab = "login") {
  $("#auth-modal").classList.remove("hidden");
  switchAuthTab(tab);
  $("#auth-error").classList.add("hidden");
}

function closeAuthModal() {
  $("#auth-modal").classList.add("hidden");
}

function switchAuthTab(tab) {
  $$(".auth-tab").forEach((btn) => btn.classList.toggle("active", btn.dataset.authTab === tab));
  if (tab === "login") {
    $("#login-form").classList.remove("hidden");
    $("#register-form").classList.add("hidden");
    $("#auth-modal-title").textContent = "Welcome back to Veridian";
    $("#auth-modal-sub").textContent = "Sign in to manage your accounts, cards, and transfers.";
  } else {
    $("#login-form").classList.add("hidden");
    $("#register-form").classList.remove("hidden");
    $("#auth-modal-title").textContent = "Open your Veridian account";
    $("#auth-modal-sub").textContent = "Instant Checking, 4.65% APY Savings, and a Virtual Visa Card.";
  }
  $("#auth-error").classList.add("hidden");
}

async function loginAsDemo() {
  try {
    await apiFetch("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        email: "demo@veridian.bank",
        password: "VeridianDemo123!",
      }),
    });
    closeAuthModal();
    await loadDashboard();
    showToast("Signed in as Alex Mercer (Demo Account)");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function loadDashboard() {
  const data = await apiFetch("/api/dashboard");
  state.dashboard = data;
  $("#landing-view").classList.add("hidden");
  $("#dashboard-view").classList.remove("hidden");
  renderDashboard();
}

function showLanding() {
  state.dashboard = null;
  $("#dashboard-view").classList.add("hidden");
  $("#landing-view").classList.remove("hidden");
}

/* ===================== DASHBOARD RENDERING ===================== */
function switchTab(view) {
  state.activeTab = view;
  $$(".side-link").forEach((btn) => btn.classList.toggle("active", btn.dataset.view === view));
  $$(".tab-panel").forEach((panel) => {
    const isTarget = panel.id === `tab-${view}`;
    panel.classList.toggle("hidden", !isTarget);
    panel.classList.toggle("active", isTarget);
  });

  const titles = {
    overview: ["Overview", "Real-time balances and ledger activity"],
    accounts: ["Accounts & Vaults", "Manage checking, high-yield savings, and goal vaults"],
    move: ["Move Money", "Atomic internal transfers, P2P payments, deposits, and withdrawals"],
    transactions: ["Transactions Ledger", "Searchable audit trail and CSV statement export"],
    cards: ["Virtual Cards", "Instant card freeze, CVV reveal, and spend limits"],
    security: ["Security & Profile", "Credential controls and session protection"],
  };
  const [title, sub] = titles[view] || ["Veridian Bank", ""];
  $("#page-title").textContent = title;
  $("#page-subtitle").textContent = sub;
  $("#sidebar").classList.remove("open");
}

function renderDashboard() {
  const d = state.dashboard;
  if (!d) return;

  const initials = d.user.full_name
    .split(" ")
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0].toUpperCase())
    .join("");
  $("#user-avatar").textContent = initials || "VB";
  $("#sidebar-user-name").textContent = d.user.full_name;
  $("#sidebar-user-email").textContent = d.user.email;
  $("#topbar-total-balance").textContent = formatMoney(d.total_balance_cents);

  renderOverview(d);
  renderAccounts(d);
  populateAccountSelectors(d);
  renderTransactionsTable(d);
  renderCards(d);
  renderProfile(d);
}

function renderOverview(d) {
  const checkingTotal = d.accounts
    .filter((a) => a.account_type === "checking")
    .reduce((sum, a) => sum + a.balance_cents, 0);
  const savingsTotal = d.accounts
    .filter((a) => a.account_type !== "checking")
    .reduce((sum, a) => sum + a.balance_cents, 0);
  const annualYield = Math.round(
    d.accounts.reduce((sum, a) => sum + a.balance_cents * (a.apy_bps / 10000), 0)
  );

  $("#kpi-total").textContent = formatMoney(d.total_balance_cents);
  $("#kpi-acct-count").textContent = `${d.accounts.length} active account${d.accounts.length === 1 ? "" : "s"}`;
  $("#kpi-checking").textContent = formatMoney(checkingTotal);
  $("#kpi-savings").textContent = formatMoney(savingsTotal);
  $("#kpi-yield").textContent = formatMoney(annualYield);

  renderCashflowChart(d);

  const recentEl = $("#overview-recent-tx");
  const recent = d.transactions.slice(0, 6);
  if (recent.length === 0) {
    recentEl.innerHTML = `<p class="muted-text">No transactions recorded yet.</p>`;
    return;
  }

  recentEl.innerHTML = recent
    .map((tx) => {
      const isIn = tx.tx_type === "deposit" || tx.tx_type === "transfer_in";
      return `
        <div class="tx-item">
          <div class="tx-left">
            <div class="tx-icon ${isIn ? "in" : "out"}">${isIn ? "↓" : "↑"}</div>
            <div class="tx-desc">
              <strong>${escapeHtml(tx.description)}</strong>
              <small>${escapeHtml(tx.counterparty)} • ${escapeHtml(tx.account_name)} • ${formatDate(tx.created_at)}</small>
            </div>
          </div>
          <div class="tx-right">
            <strong class="${isIn ? "tx-pos" : "tx-neg"}">${isIn ? "+" : "-"}${formatMoney(tx.amount_cents)}</strong>
            <small>${escapeHtml(tx.reference_id)}</small>
          </div>
        </div>
      `;
    })
    .join("");
}

function renderCashflowChart(d) {
  const chartEl = $("#cashflow-chart");
  const totals = { inflows: 0, outflows: 0, savings: 0 };
  for (const tx of d.transactions) {
    if (tx.tx_type === "deposit") totals.inflows += tx.amount_cents;
    else if (tx.tx_type === "withdrawal") totals.outflows += tx.amount_cents;
    else if (tx.tx_type === "transfer_in" && tx.category === "Savings") totals.savings += tx.amount_cents;
  }
  const checkingBal = d.accounts
    .filter((a) => a.account_type === "checking")
    .reduce((s, a) => s + a.balance_cents, 0);
  const savingsBal = d.accounts
    .filter((a) => a.account_type !== "checking")
    .reduce((s, a) => s + a.balance_cents, 0);

  const bars = [
    { label: "Total Deposits", val: totals.inflows, color: "#0a5c44" },
    { label: "Total Outflows", val: totals.outflows, color: "#c9a15a" },
    { label: "Checking", val: checkingBal, color: "#128561" },
    { label: "High-Yield", val: savingsBal, color: "#073f2f" },
  ];
  const maxVal = Math.max(100, ...bars.map((b) => b.val));

  chartEl.innerHTML = `
    <svg viewBox="0 0 560 190" width="100%" height="190" role="img" aria-label="Cashflow and liquidity bar chart">
      ${bars
        .map((b, idx) => {
          const x = 28 + idx * 132;
          const barH = Math.max(10, Math.round((b.val / maxVal) * 110));
          const y = 140 - barH;
          return `
            <rect x="${x}" y="${y}" width="84" height="${barH}" rx="10" fill="${b.color}" opacity="0.92"></rect>
            <text x="${x + 42}" y="${y - 8}" text-anchor="middle" font-size="12" font-weight="700" fill="#0e1a15">${formatMoney(b.val)}</text>
            <text x="${x + 42}" y="166" text-anchor="middle" font-size="12" fill="#52635b">${b.label}</text>
          `;
        })
        .join("")}
    </svg>
  `;
}

function renderAccounts(d) {
  const grid = $("#accounts-grid");
  grid.innerHTML = d.accounts
    .map((acct) => {
      const revealed = state.revealedAccounts.has(acct.id);
      const maskedNum = `••••••${acct.account_number.slice(-4)}`;
      const apyLabel = `${(acct.apy_bps / 100).toFixed(2)}% APY`;
      return `
        <div class="account-card">
          <div class="acct-head">
            <div>
              <h3>${escapeHtml(acct.name)}</h3>
              <small class="muted-text">${apyLabel}</small>
            </div>
            <span class="acct-type-pill">${escapeHtml(acct.account_type)}</span>
          </div>
          <div class="acct-balance">${formatMoney(acct.balance_cents)}</div>
          <div class="acct-numbers">
            <div>
              <div>Acct: <strong>${revealed ? escapeHtml(acct.account_number) : maskedNum}</strong></div>
              <div>Routing: <strong>${escapeHtml(acct.routing_number)}</strong></div>
            </div>
            <button class="btn btn-ghost btn-sm" data-toggle-acct="${acct.id}">
              ${revealed ? "Hide" : "Reveal"}
            </button>
          </div>
        </div>
      `;
    })
    .join("");

  $$("[data-toggle-acct]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.dataset.toggleAcct);
      if (state.revealedAccounts.has(id)) state.revealedAccounts.delete(id);
      else state.revealedAccounts.add(id);
      renderAccounts(state.dashboard);
    });
  });
}

function populateAccountSelectors(d) {
  const opts = d.accounts
    .map(
      (a) =>
        `<option value="${a.id}">${escapeHtml(a.name)} (••••${a.account_number.slice(-4)}) — ${formatMoney(a.balance_cents)}</option>`
    )
    .join("");

  ["#tr-from", "#tr-to-internal", "#dep-account", "#wd-account"].forEach((sel) => {
    const el = $(sel);
    const prev = el.value;
    el.innerHTML = opts;
    if (prev && d.accounts.some((a) => String(a.id) === prev)) {
      el.value = prev;
    }
  });

  if (d.accounts.length > 1 && $("#tr-from").value === $("#tr-to-internal").value) {
    $("#tr-to-internal").value = String(d.accounts[1].id);
  }

  const filterEl = $("#tx-account-filter");
  const prevFilter = filterEl.value;
  filterEl.innerHTML =
    `<option value="all">All Accounts</option>` +
    d.accounts.map((a) => `<option value="${a.id}">${escapeHtml(a.name)}</option>`).join("");
  if (prevFilter) filterEl.value = prevFilter;
}

function renderTransactionsTable(d) {
  const q = ($("#tx-search").value || "").trim().toLowerCase();
  const acctFilter = $("#tx-account-filter").value;
  const typeFilter = $("#tx-type-filter").value;

  const filtered = d.transactions.filter((tx) => {
    if (acctFilter !== "all" && String(tx.account_id) !== acctFilter) return false;
    if (typeFilter !== "all" && tx.tx_type !== typeFilter) return false;
    if (q) {
      const hay = `${tx.description} ${tx.counterparty} ${tx.reference_id} ${tx.category}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const tbody = $("#tx-table-body");
  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:var(--ink-muted);padding:24px;">No matching transactions found.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((tx) => {
      const isIn = tx.tx_type === "deposit" || tx.tx_type === "transfer_in";
      return `
        <tr>
          <td>${formatDate(tx.created_at)}</td>
          <td><code>${escapeHtml(tx.reference_id)}</code></td>
          <td>
            <strong>${escapeHtml(tx.description)}</strong><br/>
            <small style="color:var(--ink-muted)">${escapeHtml(tx.counterparty)}</small>
          </td>
          <td>${escapeHtml(tx.account_name)}</td>
          <td><span class="acct-type-pill">${escapeHtml(tx.category)}</span></td>
          <td class="num ${isIn ? "tx-pos" : "tx-neg"}">${isIn ? "+" : "-"}${formatMoney(tx.amount_cents)}</td>
          <td class="num">${formatMoney(tx.balance_after_cents)}</td>
        </tr>
      `;
    })
    .join("");
}

function exportTransactionsCsv() {
  if (!state.dashboard) return;
  const rows = [
    ["Date", "Reference ID", "Account", "Type", "Category", "Description", "Counterparty", "Amount USD", "Balance After USD"],
  ];
  for (const tx of state.dashboard.transactions) {
    const sign = tx.tx_type === "deposit" || tx.tx_type === "transfer_in" ? "" : "-";
    rows.push([
      tx.created_at,
      tx.reference_id,
      tx.account_name,
      tx.tx_type,
      tx.category,
      tx.description,
      tx.counterparty,
      `${sign}${(tx.amount_cents / 100).toFixed(2)}`,
      (tx.balance_after_cents / 100).toFixed(2),
    ]);
  }
  const csv = rows
    .map((r) => r.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(","))
    .join("\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "veridian-transactions.csv";
  link.click();
  URL.revokeObjectURL(url);
  showToast("Exported veridian-transactions.csv");
}

function renderCards(d) {
  const container = $("#cards-container");
  container.innerHTML = d.cards
    .map((card) => {
      const revealed = state.revealedCards.has(card.id);
      const formattedNum = revealed
        ? card.card_number.replace(/(.{4})/g, "$1 ").trim()
        : `•••• •••• •••• ${card.last4}`;
      const limitDollars = Math.round(card.daily_limit_cents / 100);
      return `
        <div class="card-module">
          <div class="debit-card ${card.frozen ? "frozen" : ""}">
            <div class="debit-card-top">
              <div class="card-chip"></div>
              <span class="status-chip">${card.frozen ? "FROZEN" : "ACTIVE VISA"}</span>
            </div>
            <div class="card-number">${escapeHtml(formattedNum)}</div>
            <div class="debit-card-bottom">
              <div><small>Cardholder</small><strong>${escapeHtml(card.cardholder_name)}</strong></div>
              <div><small>Expires</small><strong>${escapeHtml(card.expiry)}</strong></div>
              <div><small>CVV</small><strong>${revealed ? escapeHtml(card.cvv) : "•••"}</strong></div>
            </div>
          </div>

          <div class="card-controls">
            <div class="card-btn-row">
              <button class="btn btn-outline btn-sm" style="flex:1" data-reveal-card="${card.id}">
                ${revealed ? "Hide Details" : "Reveal Card"}
              </button>
              <button class="btn ${card.frozen ? "btn-primary" : "btn-danger"} btn-sm" style="flex:1" data-freeze-card="${card.id}" data-next-frozen="${!card.frozen}">
                ${card.frozen ? "Unfreeze Card" : "Freeze Card"}
              </button>
            </div>
            <div class="field">
              <span>Daily Spend Limit: <strong id="limit-label-${card.id}">$${limitDollars.toLocaleString("en-US")}</strong></span>
              <input type="range" min="100" max="25000" step="100" value="${limitDollars}" data-limit-slider="${card.id}" />
              <button class="btn btn-secondary btn-sm" data-save-limit="${card.id}">Save Limit</button>
            </div>
          </div>
        </div>
      `;
    })
    .join("");

  $$("[data-reveal-card]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.dataset.revealCard);
      if (state.revealedCards.has(id)) state.revealedCards.delete(id);
      else state.revealedCards.add(id);
      renderCards(state.dashboard);
    });
  });

  $$("[data-freeze-card]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.freezeCard);
      const nextFrozen = btn.dataset.nextFrozen === "true";
      try {
        await apiFetch(`/api/cards/${id}`, {
          method: "PATCH",
          body: JSON.stringify({ frozen: nextFrozen }),
        });
        await loadDashboard();
        showToast(nextFrozen ? "Card frozen immediately." : "Card unfrozen and active.");
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });

  $$("[data-limit-slider]").forEach((slider) => {
    slider.addEventListener("input", () => {
      const id = slider.dataset.limitSlider;
      $(`#limit-label-${id}`).textContent = `$${Number(slider.value).toLocaleString("en-US")}`;
    });
  });

  $$("[data-save-limit]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.saveLimit);
      const slider = $(`[data-limit-slider="${id}"]`);
      const limitCents = Number(slider.value) * 100;
      try {
        await apiFetch(`/api/cards/${id}`, {
          method: "PATCH",
          body: JSON.stringify({ daily_limit_cents: limitCents }),
        });
        await loadDashboard();
        showToast("Updated card daily spend limit.");
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });
}

function renderProfile(d) {
  $("#prof-name").textContent = d.user.full_name;
  $("#prof-email").textContent = d.user.email;
  $("#prof-created").textContent = formatDate(d.user.created_at);
}

/* ===================== MOVE MONEY MODES ===================== */
function setMoveMode(mode) {
  state.moveMode = mode;
  $$(".mode-pill").forEach((b) => b.classList.toggle("active", b.dataset.moveMode === mode));
  $("#transfer-form").classList.toggle("hidden", mode !== "transfer");
  $("#deposit-form").classList.toggle("hidden", mode !== "deposit");
  $("#withdraw-form").classList.toggle("hidden", mode !== "withdraw");
  $("#move-error").classList.add("hidden");
}

function setTransferScope(scope) {
  state.transferScope = scope;
  $$(".scope-btn").forEach((b) => b.classList.toggle("active", b.dataset.scope === scope));
  $("#tr-to-internal-wrap").classList.toggle("hidden", scope !== "internal");
  $("#tr-to-p2p-wrap").classList.toggle("hidden", scope !== "p2p");
  $("#move-error").classList.add("hidden");
}

/* ===================== EVENT WIRING ===================== */
function bindEvents() {
  // Yield Calculator
  ["#calc-initial", "#calc-monthly", "#calc-years"].forEach((sel) => {
    $(sel).addEventListener("input", updateYieldCalculator);
  });
  updateYieldCalculator();

  // Landing & Modal triggers
  $("#nav-signin-btn").addEventListener("click", () => openAuthModal("login"));
  $("#footer-signin-btn").addEventListener("click", () => openAuthModal("login"));
  $("#nav-open-btn").addEventListener("click", () => openAuthModal("register"));
  $("#hero-open-btn").addEventListener("click", () => openAuthModal("register"));
  $("#footer-open-btn").addEventListener("click", () => openAuthModal("register"));

  $("#nav-demo-btn").addEventListener("click", loginAsDemo);
  $("#hero-demo-btn").addEventListener("click", loginAsDemo);
  $("#modal-demo-btn").addEventListener("click", loginAsDemo);
  $("#auth-close-btn").addEventListener("click", closeAuthModal);

  $$(".auth-tab").forEach((tab) => {
    tab.addEventListener("click", () => switchAuthTab(tab.dataset.authTab));
  });

  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#auth-error").classList.add("hidden");
    try {
      await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: $("#login-email").value,
          password: $("#login-password").value,
        }),
      });
      closeAuthModal();
      await loadDashboard();
      showToast("Signed in successfully.");
    } catch (err) {
      $("#auth-error").textContent = err.message;
      $("#auth-error").classList.remove("hidden");
    }
  });

  $("#register-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#auth-error").classList.add("hidden");
    const rawDep = $("#reg-deposit").value;
    const depFloat = Number.parseFloat(rawDep || "0");
    if (!Number.isFinite(depFloat) || depFloat < 0) {
      $("#auth-error").textContent = "Please enter a valid opening deposit.";
      $("#auth-error").classList.remove("hidden");
      return;
    }
    try {
      await apiFetch("/api/auth/register", {
        method: "POST",
        body: JSON.stringify({
          full_name: $("#reg-name").value,
          email: $("#reg-email").value,
          password: $("#reg-password").value,
          initial_deposit_cents: Math.round(depFloat * 100),
        }),
      });
      closeAuthModal();
      await loadDashboard();
      showToast("Welcome to Veridian Bank! Your accounts are active.");
    } catch (err) {
      $("#auth-error").textContent = err.message;
      $("#auth-error").classList.remove("hidden");
    }
  });

  // Dashboard navigation
  $$(".side-link").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.view));
  });
  $("#menu-toggle-btn").addEventListener("click", () => $("#sidebar").classList.add("open"));
  $("#sidebar-close-btn").addEventListener("click", () => $("#sidebar").classList.remove("open"));
  $("#view-all-tx-btn").addEventListener("click", () => switchTab("transactions"));
  $("#quick-card-btn").addEventListener("click", () => switchTab("cards"));
  $("#quick-move-btn").addEventListener("click", () => {
    switchTab("move");
    setMoveMode("transfer");
  });

  $$("[data-quick-move]").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchTab("move");
      setMoveMode(btn.dataset.quickMove);
    });
  });

  $$(".mode-pill").forEach((btn) => {
    btn.addEventListener("click", () => setMoveMode(btn.dataset.moveMode));
  });
  $$(".scope-btn").forEach((btn) => {
    btn.addEventListener("click", () => setTransferScope(btn.dataset.scope));
  });
  $("#fill-elena-btn").addEventListener("click", () => {
    $("#tr-recipient").value = "elena@veridian.bank";
  });

  // Create Sub-Account
  $("#create-account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/accounts", {
        method: "POST",
        body: JSON.stringify({
          name: $("#new-acct-name").value,
          account_type: $("#new-acct-type").value,
        }),
      });
      $("#new-acct-name").value = "";
      await loadDashboard();
      showToast("New account created.");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Execute Transfer
  $("#transfer-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#move-error").classList.add("hidden");
    const amountCents = parseDollarsToCents($("#tr-amount").value);
    if (!amountCents) {
      $("#move-error").textContent = "Enter a valid transfer amount greater than $0.00.";
      $("#move-error").classList.remove("hidden");
      return;
    }

    const payload = {
      from_account_id: Number($("#tr-from").value),
      amount_cents: amountCents,
      description: $("#tr-desc").value || "Funds Transfer",
    };
    if (state.transferScope === "internal") {
      payload.to_account_id = Number($("#tr-to-internal").value);
    } else {
      payload.recipient_identifier = $("#tr-recipient").value;
    }

    try {
      const res = await apiFetch("/api/transactions/transfer", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      $("#tr-amount").value = "";
      $("#tr-desc").value = "";
      await loadDashboard();
      showToast(`Transfer settled (${res.reference_id})`);
    } catch (err) {
      $("#move-error").textContent = err.message;
      $("#move-error").classList.remove("hidden");
    }
  });

  // Deposit
  $("#deposit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#move-error").classList.add("hidden");
    const amountCents = parseDollarsToCents($("#dep-amount").value);
    if (!amountCents) {
      $("#move-error").textContent = "Enter a valid deposit amount.";
      $("#move-error").classList.remove("hidden");
      return;
    }
    try {
      const res = await apiFetch("/api/transactions/deposit", {
        method: "POST",
        body: JSON.stringify({
          account_id: Number($("#dep-account").value),
          amount_cents: amountCents,
          category: $("#dep-category").value,
          description: $("#dep-desc").value || "Direct Deposit",
        }),
      });
      $("#dep-amount").value = "";
      $("#dep-desc").value = "";
      await loadDashboard();
      showToast(`Deposit posted (${res.reference_id})`);
    } catch (err) {
      $("#move-error").textContent = err.message;
      $("#move-error").classList.remove("hidden");
    }
  });

  // Withdraw
  $("#withdraw-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#move-error").classList.add("hidden");
    const amountCents = parseDollarsToCents($("#wd-amount").value);
    if (!amountCents) {
      $("#move-error").textContent = "Enter a valid withdrawal amount.";
      $("#move-error").classList.remove("hidden");
      return;
    }
    try {
      const res = await apiFetch("/api/transactions/withdraw", {
        method: "POST",
        body: JSON.stringify({
          account_id: Number($("#wd-account").value),
          amount_cents: amountCents,
          category: $("#wd-category").value,
          description: $("#wd-desc").value || "ATM / ACH Withdrawal",
        }),
      });
      $("#wd-amount").value = "";
      $("#wd-desc").value = "";
      await loadDashboard();
      showToast(`Withdrawal completed (${res.reference_id})`);
    } catch (err) {
      $("#move-error").textContent = err.message;
      $("#move-error").classList.remove("hidden");
    }
  });

  // Ledger filters & CSV export
  ["#tx-search", "#tx-account-filter", "#tx-type-filter"].forEach((sel) => {
    $(sel).addEventListener("input", () => renderTransactionsTable(state.dashboard));
    $(sel).addEventListener("change", () => renderTransactionsTable(state.dashboard));
  });
  $("#export-csv-btn").addEventListener("click", exportTransactionsCsv);

  // Change password
  $("#change-password-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#pw-error").classList.add("hidden");
    try {
      await apiFetch("/api/auth/password", {
        method: "POST",
        body: JSON.stringify({
          current_password: $("#pw-current").value,
          new_password: $("#pw-next").value,
        }),
      });
      $("#pw-current").value = "";
      $("#pw-next").value = "";
      showToast("Password updated securely.");
    } catch (err) {
      $("#pw-error").textContent = err.message;
      $("#pw-error").classList.remove("hidden");
    }
  });

  // Sign out
  $("#logout-btn").addEventListener("click", async () => {
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    showLanding();
    showToast("Signed out.");
  });
}

async function init() {
  bindEvents();
  try {
    await loadDashboard();
  } catch {
    showLanding();
  }
}

document.addEventListener("DOMContentLoaded", init);