const REFRESH_MESSAGES = {
  complete: "Sources refreshed.",
  errors: "Refresh finished with source errors. See source health.",
  busy: "A refresh is already running.",
  failed: "Refresh could not start. Check the server log and source configuration.",
};

let loadingMore = false;
let refreshing = false;
let savingResume = false;
let filterRequestId = 0;
let toastTimer = null;

function getResults() {
  return document.querySelector("#listing-results");
}

function getStatus() {
  return document.querySelector("#page-status");
}

function isPlainPrimaryClick(event) {
  return (
    !event.defaultPrevented &&
    event.button === 0 &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.shiftKey &&
    !event.altKey
  );
}

function parseHtml(html) {
  return new DOMParser().parseFromString(html, "text/html");
}

async function fetchPage(url) {
  const response = await fetch(url, { headers: { Accept: "text/html" } });
  if (!response.ok) throw new Error("Page request failed");
  return parseHtml(await response.text());
}

const DEFAULT_SORT = "random";

function buildFilterUrl(form, { explicitSort = false } = {}) {
  const action = form.getAttribute("action") || window.location.pathname;
  const formData = new FormData(form);
  const queryText = String(formData.get("q") || "").trim();
  const params = new URLSearchParams();
  for (const [key, value] of formData.entries()) {
    const str = String(value || "").trim();
    if (!str) continue;
    if (key === "sort") {
      if (!explicitSort && queryText && str === DEFAULT_SORT) continue;
      if (str === DEFAULT_SORT && !queryText) continue;
    }
    params.set(key, str);
  }
  const query = params.toString();
  return query ? `${action}?${query}` : action;
}

function showToast(message, variant = "neutral", { undoLabel = "", onUndo = null, durationMs = null } = {}) {
  if (!message || !document.body) return;
  let toast = document.querySelector("#workspace-toast");
  if (!toast) {
    toast = document.createElement("div");
    toast.id = "workspace-toast";
    toast.setAttribute("aria-live", "polite");
    toast.setAttribute("aria-atomic", "true");
    document.body.append(toast);
  }
  toast.dataset.variant = variant;
  toast.replaceChildren();

  const msgSpan = document.createElement("span");
  msgSpan.className = "toast-message";
  msgSpan.textContent = message;
  toast.append(msgSpan);

  const hasUndo = typeof onUndo === "function";
  if (hasUndo) {
    const undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "toast-undo";
    undoBtn.textContent = undoLabel || "Undo";
    undoBtn.addEventListener("click", () => {
      undoBtn.disabled = true;
      if (toastTimer !== null) {
        clearTimeout(toastTimer);
        toastTimer = null;
      }
      toast.classList.remove("is-visible");
      toast.classList.remove("has-action");
      onUndo();
    });
    toast.append(undoBtn);
  }

  toast.classList.toggle("has-action", hasUndo);
  toast.classList.add("is-visible");
  if (toastTimer !== null) clearTimeout(toastTimer);
  const timeout = typeof durationMs === "number" && durationMs > 0 ? durationMs : hasUndo ? 6000 : 3500;
  toastTimer = window.setTimeout(() => {
    toast.classList.remove("is-visible");
    toast.classList.remove("has-action");
    toastTimer = null;
  }, timeout);
}

function selectListingCard(card) {
  if (!card || !card.isConnected) return;
  const previous = document.querySelectorAll('.listing[data-selected="1"], .listing.is-selected');
  for (const other of previous) {
    if (other === card) continue;
    delete other.dataset.selected;
    other.classList.remove("is-selected");
    other.querySelector(".selected-indicator")?.remove();
  }
  card.dataset.selected = "1";
  card.classList.add("is-selected");
  const tags = card.querySelector(".tags");
  if (tags && !tags.querySelector(".selected-indicator")) {
    const indicator = document.createElement("span");
    indicator.className = "selected-indicator";
    indicator.textContent = "Selected";
    tags.append(indicator);
  }
}

function pulseCardUpdated(card) {
  if (!card || !card.isConnected) return;
  card.classList.remove("just-updated");
  void card.offsetWidth;
  card.classList.add("just-updated");
  if (card._updateTimer) clearTimeout(card._updateTimer);
  card._updateTimer = window.setTimeout(() => {
    card.classList.remove("just-updated");
    delete card._updateTimer;
  }, 900);
}

function findFitElement(card) {
  const details = card.querySelector("details.fit");
  if (details) return details;
  const prompt = card.querySelector("p.fit-prompt");
  if (prompt) return prompt;
  const link = card.querySelector('a[href="#resume"]');
  return link ? link.closest("p") : null;
}

function showEmptyIfNeeded(section) {
  const results = section?.querySelector("#listing-results");
  if (!results || results.querySelector(".listing")) return;
  const existing = results.nextElementSibling;
  if (existing && existing.matches("p.panel")) return;
  const empty = document.createElement("p");
  empty.className = "panel";
  empty.textContent = "No listings match this search.";
  results.after(empty);
}

function captureCardPosition(card) {
  return {
    parent: card.parentElement,
    nextSibling: card.nextElementSibling,
    section: card.closest("#listings-section"),
  };
}

function clearCardSelection(card) {
  delete card.dataset.selected;
  card.classList.remove("is-selected");
  card.querySelector(".selected-indicator")?.remove();
}

function restoreCard(card, position, state, actionPath) {
  const parent = position?.parent;
  if (parent && parent.isConnected) {
    const nextSibling = position.nextSibling;
    if (nextSibling && nextSibling.parentElement === parent) {
      parent.insertBefore(card, nextSibling);
    } else {
      parent.append(card);
    }
    const emptyPanel = parent.nextElementSibling;
    if (emptyPanel && emptyPanel.matches("p.panel")) {
      emptyPanel.remove();
    }
  }
  updateCardState(card, state, actionPath);
}

async function postListingUpdate(actionPath, fields) {
  const body = fields instanceof URLSearchParams ? fields : new URLSearchParams(fields);
  const response = await fetch(actionPath, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/x-www-form-urlencoded",
    },
    body: body.toString(),
    keepalive: true,
  });
  if (!response.ok) throw new Error("Listing update failed");
  const data = await response.json();
  if (!data.ok) throw new Error("Listing update rejected");
  return data;
}

function setNotice(message) {
  const main = document.querySelector("main#workspace");
  if (!main) return;
  let notice = main.querySelector(":scope > p.notice");
  if (!notice) {
    notice = document.createElement("p");
    notice.className = "notice";
    notice.setAttribute("role", "status");
    const toolbar = main.querySelector(":scope > .toolbar");
    if (toolbar) toolbar.after(notice);
    else main.prepend(notice);
  }
  notice.textContent = message;
}

function syncFilterControls(form, params) {
  const searchInput = form.querySelector('input[name="q"]');
  const hasQuery = Boolean((params.get("q") || "").trim());
  if (searchInput) searchInput.value = params.get("q") || "";
  for (const select of form.querySelectorAll("select[name]")) {
    const name = select.name;
    let value;
    if (name === "sort") {
      value = params.get("sort") || (hasQuery ? "relevance" : DEFAULT_SORT);
    } else {
      value = params.get(name) || "";
    }
    select.value = value;
    if (select.value !== value) {
      select.value = name === "sort" ? DEFAULT_SORT : "";
    }
  }
}

function updateCardState(card, state, actionPath) {
  const applied = Boolean(state.applied);
  const saved = Boolean(state.saved);
  const dismissed = Boolean(state.dismissed);
  card.dataset.applied = applied ? "1" : "0";
  card.dataset.saved = saved ? "1" : "0";

  const appliedButton = card.querySelector('form[action="/applied"] button[name="applied"]');
  if (appliedButton) {
    appliedButton.value = applied ? "0" : "1";
    appliedButton.textContent = applied ? "Undo applied" : "Mark applied";
    appliedButton.classList.toggle("is-applied", applied);
    appliedButton.setAttribute("aria-pressed", applied ? "true" : "false");
  }

  const saveButton = card.querySelector('form[action="/save"] button[name="saved"]');
  if (saveButton) {
    saveButton.value = saved ? "0" : "1";
    saveButton.textContent = saved ? "Remove saved listing" : "Save listing";
    saveButton.classList.toggle("is-saved", saved);
    saveButton.setAttribute("aria-pressed", saved ? "true" : "false");
  }

  const badge = card.querySelector(".applied-status");
  if (badge) {
    badge.textContent = applied ? "Applied" : "Not applied";
    badge.className = applied ? "applied-status current" : "applied-status";
  }

  const tags = card.querySelector(".tags");
  if (tags) {
    let savedBadge = tags.querySelector(".saved-status");
    if (saved && !savedBadge) {
      savedBadge = document.createElement("span");
      savedBadge.className = "saved-status saved";
      savedBadge.textContent = "Saved";
      if (badge) badge.after(savedBadge);
      else tags.append(savedBadge);
    } else if (!saved && savedBadge) {
      savedBadge.remove();
    }
  }

  const section = card.closest("#listings-section");
  const status = getStatus();
  const listingUrl = state.url || card.dataset.url;

  if (actionPath === "/dismiss") {
    if (dismissed) {
      const position = captureCardPosition(card);
      const hadFocus = card.contains(document.activeElement);
      clearCardSelection(card);
      card.remove();
      showEmptyIfNeeded(section);
      if (hadFocus && status) status.focus();
      const message = "Listing removed.";
      if (status) status.textContent = message;
      showToast(message, "removed", {
        undoLabel: "Undo",
        onUndo: async () => {
          try {
            const restored = await postListingUpdate("/dismiss", {
              url: listingUrl,
              dismissed: "0",
            });
            restoreCard(card, position, restored, "/dismiss");
          } catch {
            const err = "Could not restore listing. Try again.";
            const liveStatus = getStatus();
            if (liveStatus) liveStatus.textContent = err;
            showToast(err, "error");
          }
        },
      });
      return;
    }
    pulseCardUpdated(card);
    const message = "Listing restored.";
    if (status) status.textContent = message;
    showToast(message, "neutral");
    return;
  }

  if (actionPath === "/applied" && applied && window.location.pathname !== "/saved") {
    const position = captureCardPosition(card);
    const hadFocus = card.contains(document.activeElement);
    clearCardSelection(card);
    card.remove();
    showEmptyIfNeeded(section);
    if (hadFocus && status) status.focus();
    const message = "Moved to Applied.";
    if (status) status.textContent = message;
    showToast(message, "applied", {
      undoLabel: "Undo",
      onUndo: async () => {
        try {
          const undone = await postListingUpdate("/applied", {
            url: listingUrl,
            applied: "0",
          });
          restoreCard(card, position, undone, "/applied");
        } catch {
          const err = "Could not update listing. Try again.";
          const liveStatus = getStatus();
          if (liveStatus) liveStatus.textContent = err;
          showToast(err, "error");
        }
      },
    });
    return;
  }

  const params = new URLSearchParams(window.location.search);
  const activeApplied = window.location.pathname === "/saved" ? (params.get("applied") || "") : "";
  const removeForSavedView = window.location.pathname === "/saved" && !saved && !applied;
  const removeForAppliedFilter =
    (activeApplied === "applied" && !applied) ||
    (activeApplied === "not-applied" && applied);

  if (removeForSavedView || removeForAppliedFilter) {
    const hadFocus = card.contains(document.activeElement);
    clearCardSelection(card);
    card.remove();
    showEmptyIfNeeded(section);
    if (hadFocus && status) status.focus();
  } else {
    pulseCardUpdated(card);
  }

  let message;
  let variant;
  if (actionPath === "/applied") {
    message = applied ? "Marked applied and saved." : "Application status cleared.";
    variant = applied ? "applied" : "neutral";
  } else {
    message = saved ? "Listing saved." : "Removed from saved listings.";
    variant = saved ? "saved" : "neutral";
  }

  if (status) {
    status.textContent = message;
  }
  showToast(message, variant);
}

async function handleLoadMore(link) {
  if (loadingMore) return;
  const results = getResults();
  const status = getStatus();
  if (!results) return;

  loadingMore = true;
  link.setAttribute("aria-disabled", "true");
  results.setAttribute("aria-busy", "true");
  if (status) status.textContent = "Loading listings…";

  try {
    const page = await fetchPage(link.href);
    const nextResults = page.querySelector("#listing-results");
    if (!nextResults) throw new Error("Listing page missing");
    const cards = Array.from(nextResults.children);
    const next = page.querySelector("#load-more");
    const keepFocus = document.activeElement === link || document.activeElement === document.body;

    results.append(...cards);
    if (next) link.href = next.getAttribute("href");
    else link.remove();
    results.removeAttribute("aria-busy");
    if (status) {
      status.textContent = cards.length
        ? `${cards.length} more ${cards.length === 1 ? "listing" : "listings"} loaded.`
        : "No more listings.";
    }
    if (keepFocus) (cards[0]?.querySelector("h3") ?? status)?.focus();
  } catch {
    if (status) status.textContent = "Could not load listings. Activate Load more to retry.";
  } finally {
    link.removeAttribute("aria-disabled");
    results.removeAttribute("aria-busy");
    loadingMore = false;
  }
}

async function loadListingsView(targetUrl, { pushState = false, syncForm = false } = {}) {
  const currentSection = document.querySelector("#listings-section");
  if (!currentSection) {
    window.location.assign(targetUrl);
    return;
  }

  const requestId = ++filterRequestId;
  currentSection.setAttribute("aria-busy", "true");
  const initialStatus = getStatus();
  if (initialStatus) initialStatus.textContent = "Updating listings…";

  try {
    const doc = await fetchPage(targetUrl);
    if (requestId !== filterRequestId) return;
    const nextSection = doc.querySelector("#listings-section");
    if (!nextSection) throw new Error("Listings section missing");
    const liveSection = document.querySelector("#listings-section");
    if (!liveSection) return;
    liveSection.replaceWith(nextSection);

    const nextTabs = doc.querySelector("#track-tabs");
    const liveTabs = document.querySelector("#track-tabs");
    if (nextTabs && liveTabs) {
      liveTabs.replaceWith(nextTabs);
    }

    for (const returnInput of document.querySelectorAll('#resume input[name="return_to"]')) {
      returnInput.value = targetUrl;
    }

    if (syncForm) {
      const filterForm = document.querySelector("form.filters");
      if (filterForm) {
        const parsed = new URL(targetUrl, window.location.origin);
        syncFilterControls(filterForm, parsed.searchParams);
      }
    }
    if (pushState) {
      const currentUrl = window.location.pathname + window.location.search;
      if (targetUrl !== currentUrl) {
        window.history.pushState({ workspaceUrl: targetUrl }, "", targetUrl);
      }
    }
    const status = getStatus();
    if (status) {
      const count = nextSection.querySelectorAll("#listing-results .listing").length;
      status.textContent = count
        ? `${count} ${count === 1 ? "listing" : "listings"} shown.`
        : "No listings match this search.";
    }
  } catch {
    if (requestId !== filterRequestId) return;
    const liveSection = document.querySelector("#listings-section");
    if (liveSection) liveSection.removeAttribute("aria-busy");
    const status = getStatus();
    if (status) status.textContent = "Could not update listings. Try again.";
  }
}

async function handleListingAction(form, card, submitter) {
  if (card.dataset.pending === "1") return;
  const actionPath = form.getAttribute("action");
  const button = submitter || form.querySelector("button[name]");
  const body = new URLSearchParams(new FormData(form));
  if (button && button.name) {
    body.set(button.name, button.value);
  }

  card.dataset.pending = "1";
  card.setAttribute("aria-busy", "true");
  if (button) button.setAttribute("aria-disabled", "true");

  try {
    const data = await postListingUpdate(actionPath, body);
    updateCardState(card, data, actionPath);
  } catch {
    const message = "Could not update listing. Try again.";
    const status = getStatus();
    if (status) status.textContent = message;
    showToast(message, "error");
  } finally {
    delete card.dataset.pending;
    card.removeAttribute("aria-busy");
    if (button) button.removeAttribute("aria-disabled");
  }
}

async function refreshVisibleFitAndResumes() {
  const currentUrl = new URL(window.location.href);
  const activeSeed = document.querySelector("#listings-section")?.dataset.seed || "";
  if (activeSeed && !currentUrl.searchParams.has("seed")) {
    currentUrl.searchParams.set("seed", activeSeed);
  }
  const doc = await fetchPage(currentUrl.pathname + currentUrl.search);
  const nextResume = doc.querySelector("#resume");
  const liveResume = document.querySelector("#resume");
  if (nextResume && liveResume) {
    liveResume.replaceWith(nextResume);
  }

  const remaining = new Map();
  for (const card of document.querySelectorAll("#listing-results .listing[data-url]")) {
    remaining.set(card.dataset.url, card);
  }

  const applyFromDoc = (sourceDoc) => {
    for (const fetchedCard of sourceDoc.querySelectorAll("#listing-results .listing[data-url]")) {
      const currentCard = remaining.get(fetchedCard.dataset.url);
      if (!currentCard) continue;
      const newFit = findFitElement(fetchedCard);
      const oldFit = findFitElement(currentCard);
      if (newFit && oldFit) {
        if (oldFit.tagName === "DETAILS" && oldFit.open && newFit.tagName === "DETAILS") {
          newFit.open = true;
        }
        oldFit.replaceWith(newFit);
      }
      const newMatch = fetchedCard.querySelector(".tags .resume-match");
      const oldMatch = currentCard.querySelector(".tags .resume-match");
      if (newMatch && oldMatch) {
        oldMatch.replaceWith(newMatch.cloneNode(true));
      } else if (newMatch && !oldMatch) {
        const trackTag = currentCard.querySelector(".tags .track");
        if (trackTag) trackTag.after(newMatch.cloneNode(true));
        else currentCard.querySelector(".tags")?.append(newMatch.cloneNode(true));
      } else if (!newMatch && oldMatch) {
        oldMatch.remove();
      }
      remaining.delete(fetchedCard.dataset.url);
    }
  };

  applyFromDoc(doc);
  let nextLink = doc.querySelector("#load-more");
  let nextUrl = nextLink ? nextLink.getAttribute("href") : "";
  let pagesFetched = 1;
  while (remaining.size > 0 && nextUrl && pagesFetched < 10) {
    const nextDoc = await fetchPage(nextUrl);
    pagesFetched += 1;
    applyFromDoc(nextDoc);
    nextLink = nextDoc.querySelector("#load-more");
    nextUrl = nextLink ? nextLink.getAttribute("href") : "";
  }
}

async function handleResumeSubmit(form, submitter) {
  if (savingResume) return;
  const section = form.closest("#resume");
  const button = submitter || form.querySelector("button");
  const body = new URLSearchParams(new FormData(form));

  savingResume = true;
  if (section) section.setAttribute("aria-busy", "true");
  if (button) button.setAttribute("aria-disabled", "true");

  try {
    const response = await fetch(form.getAttribute("action"), {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
      },
      body: body.toString(),
    });
    if (!response.ok) throw new Error("Resume update failed");
    const data = await response.json();
    if (!data.ok) throw new Error("Resume update rejected");

    await refreshVisibleFitAndResumes();

    const status = getStatus();
    const resumeText = (form.querySelector('textarea[name="resume"]')?.value || "").trim();
    const msg = resumeText
      ? "Resume saved and fit details updated."
      : "Resume cleared.";
    if (status) status.textContent = msg;
    showToast(msg, "saved");
  } catch {
    const status = getStatus();
    if (status) status.textContent = "Could not save resume. Try again.";
    showToast("Could not save resume. Try again.", "error");
  } finally {
    document.querySelector("#resume")?.removeAttribute("aria-busy");
    if (button && button.isConnected) button.removeAttribute("aria-disabled");
    savingResume = false;
  }
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const comma = result.indexOf(",");
      if (comma === -1) {
        reject(new Error("Could not encode file"));
        return;
      }
      resolve(result.slice(comma + 1));
    };
    reader.onerror = () => reject(new Error("Could not read file"));
    reader.readAsDataURL(file);
  });
}

async function handleResumeFileUpload(input) {
  const file = input.files?.[0];
  const track = input.dataset.track || "";
  if (!file || !track || savingResume) return;
  const section = document.querySelector("#resume");
  savingResume = true;
  if (section) section.setAttribute("aria-busy", "true");
  try {
    const content_base64 = await fileToBase64(file);
    const response = await fetch("/resume/upload", {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        track,
        filename: file.name,
        content_base64,
        return_to: window.location.pathname + window.location.search,
      }),
    });
    const data = await response.json().catch(() => ({ ok: false, error: "Upload failed" }));
    if (!response.ok || !data.ok) {
      throw new Error(data.error || "Could not extract resume");
    }
    await refreshVisibleFitAndResumes();
    const skillCount = Array.isArray(data.skills) ? data.skills.length : 0;
    const msg = `Extracted ${file.name} (${skillCount} skills).`;
    const status = getStatus();
    if (status) status.textContent = msg;
    showToast(msg, "saved");
  } catch (err) {
    const msg = err instanceof Error && err.message ? err.message : "Could not upload resume.";
    const status = getStatus();
    if (status) status.textContent = msg;
    showToast(msg, "error");
  } finally {
    input.value = "";
    document.querySelector("#resume")?.removeAttribute("aria-busy");
    savingResume = false;
  }
}

async function handleResumeSlotClear(form, submitter) {
  if (savingResume) return;
  const section = document.querySelector("#resume");
  const button = submitter || form.querySelector("button");
  const body = new URLSearchParams(new FormData(form));
  savingResume = true;
  if (section) section.setAttribute("aria-busy", "true");
  if (button) button.setAttribute("aria-disabled", "true");
  try {
    const response = await fetch("/resume/upload", {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
      },
      body: body.toString(),
    });
    const data = await response.json().catch(() => ({ ok: false }));
    if (!response.ok || !data.ok) throw new Error("Could not clear resume slot");
    await refreshVisibleFitAndResumes();
    const msg = "Resume track cleared.";
    const status = getStatus();
    if (status) status.textContent = msg;
    showToast(msg, "neutral");
  } catch {
    showToast("Could not clear resume track.", "error");
  } finally {
    document.querySelector("#resume")?.removeAttribute("aria-busy");
    if (button && button.isConnected) button.removeAttribute("aria-disabled");
    savingResume = false;
  }
}

function normalizeSourceFilter(raw) {
  const value = String(raw || "").trim().toLowerCase();
  if (!value || value === "all" || value.startsWith("all ")) return "all";
  if (value === "yielding" || value.startsWith("yielding")) return "yielding";
  if (value === "error" || value === "outage" || value === "outages" || value.startsWith("outage")) return "error";
  if (value === "zero" || value === "zero-yield" || value === "zero yield" || value.startsWith("zero")) return "zero";
  if (value === "pending" || value.startsWith("pending")) return "pending";
  return value;
}

function getSourceCardState(card) {
  if (card.dataset.state) return normalizeSourceFilter(card.dataset.state);
  const status = (card.dataset.status || "").toLowerCase();
  if (status === "error" || status === "outage") return "error";
  if (status === "pending") return "pending";
  if (status === "ok") {
    const count = Number(card.dataset.count ?? card.dataset.yield);
    return Number.isFinite(count) && count > 0 ? "yielding" : "zero";
  }
  const tagText = (card.querySelector(".tags")?.textContent || "").toLowerCase();
  if (tagText.includes("outage") || card.querySelector(".tags .attention")) return "error";
  if (tagText.includes("awaiting") || tagText.includes("pending")) return "pending";
  for (const dt of card.querySelectorAll("dt")) {
    if (dt.textContent && dt.textContent.toLowerCase().includes("yield")) {
      const dd = dt.nextElementSibling;
      const count = Number.parseInt(dd?.textContent || "", 10);
      return Number.isFinite(count) && count > 0 ? "yielding" : "zero";
    }
  }
  return "zero";
}

function getSourceFilterButtonValue(button) {
  const raw =
    button.dataset.sourceFilter ||
    button.dataset.filter ||
    button.dataset.status ||
    button.textContent ||
    "";
  return normalizeSourceFilter(raw);
}

function setActiveSourceFilterButton(filterBar, activeBtn) {
  for (const btn of filterBar.querySelectorAll("button")) {
    const active = btn === activeBtn;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  }
}

function applySourcesFilter() {
  const section = document.querySelector("#sources");
  if (!section) return;
  const filterBar = section.querySelector(".sources-filter");
  const grid = section.querySelector(".source-grid");
  if (!filterBar || !grid) return;

  const searchInput = filterBar.querySelector("#source-search");
  const query = (searchInput?.value || "").trim().toLowerCase();
  const activeBtn = filterBar.querySelector('button.is-active, button[aria-pressed="true"]');
  const activeFilter = activeBtn ? getSourceFilterButtonValue(activeBtn) : "all";

  const cards = Array.from(grid.querySelectorAll(".source"));
  let visible = 0;
  for (const card of cards) {
    const state = getSourceCardState(card);
    const matchesStatus = activeFilter === "all" || state === activeFilter;
    let matchesQuery = true;
    if (query) {
      const name = card.dataset.source || card.querySelector("h3")?.textContent || "";
      const err = card.querySelector(".error")?.textContent || "";
      matchesQuery = `${name} ${err}`.toLowerCase().includes(query);
    }
    const show = matchesStatus && matchesQuery;
    card.hidden = !show;
    if (show) visible += 1;
  }

  const statusEl = section.querySelector("#sources-filter-status, .sources-filter-count");
  if (statusEl) {
    statusEl.textContent = `Showing ${visible} of ${cards.length} sources`;
  }

  let emptyEl = section.querySelector(".sources-empty");
  if (cards.length > 0 && visible === 0) {
    if (!emptyEl) {
      emptyEl = document.createElement("p");
      emptyEl.className = "panel sources-empty";
      emptyEl.textContent = "No sources match this filter.";
      grid.after(emptyEl);
    }
    emptyEl.hidden = false;
  } else if (emptyEl) {
    emptyEl.hidden = true;
  }
}

async function handleRefreshSubmit(form, submitter) {
  if (refreshing) return;
  const sources = document.querySelector("#sources");
  const listings = document.querySelector("#listings-section");
  const button = submitter || form.querySelector("button");
  const body = new URLSearchParams(new FormData(form));
  const selectedUrl = document.querySelector('.listing[data-selected="1"]')?.dataset.url || "";

  refreshing = true;
  if (sources) sources.setAttribute("aria-busy", "true");
  if (listings) listings.setAttribute("aria-busy", "true");
  if (button) button.setAttribute("aria-disabled", "true");

  try {
    const response = await fetch(form.getAttribute("action"), {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
      },
      body: body.toString(),
    });
    if (!response.ok) throw new Error("Refresh failed");
    const data = await response.json();
    if (!data.ok) throw new Error("Refresh rejected");

    const doc = await fetchPage(window.location.pathname + window.location.search);
    const nextTabs = doc.querySelector("#track-tabs");
    const liveTabs = document.querySelector("#track-tabs");
    if (nextTabs && liveTabs) {
      liveTabs.replaceWith(nextTabs);
    }

    const nextListings = doc.querySelector("#listings-section");
    const liveListings = document.querySelector("#listings-section");
    if (nextListings && liveListings) {
      liveListings.replaceWith(nextListings);
      if (selectedUrl) {
        for (const card of nextListings.querySelectorAll(".listing[data-url]")) {
          if (card.dataset.url === selectedUrl) {
            selectListingCard(card);
            break;
          }
        }
      }
    }

    const nextSources = doc.querySelector("#sources");
    const liveSources = document.querySelector("#sources");
    if (nextSources && liveSources) {
      const prevSearch = liveSources.querySelector("#source-search")?.value || "";
      const prevActiveBtn = liveSources.querySelector(
        '.sources-filter button.is-active, .sources-filter button[aria-pressed="true"]'
      );
      const prevFilter = prevActiveBtn ? getSourceFilterButtonValue(prevActiveBtn) : "all";
      liveSources.replaceWith(nextSources);
      const nextFilterBar = nextSources.querySelector(".sources-filter");
      if (nextFilterBar) {
        const nextSearch = nextFilterBar.querySelector("#source-search");
        if (nextSearch && prevSearch) nextSearch.value = prevSearch;
        if (prevFilter && prevFilter !== "all") {
          for (const btn of nextFilterBar.querySelectorAll("button")) {
            if (getSourceFilterButtonValue(btn) === prevFilter) {
              setActiveSourceFilterButton(nextFilterBar, btn);
              break;
            }
          }
        }
        if (prevSearch || prevFilter !== "all") {
          applySourcesFilter();
        }
      }
    }

    setNotice(REFRESH_MESSAGES[data.outcome] || REFRESH_MESSAGES.complete);
  } catch {
    setNotice(REFRESH_MESSAGES.failed);
  } finally {
    document.querySelector("#sources")?.removeAttribute("aria-busy");
    document.querySelector("#listings-section")?.removeAttribute("aria-busy");
    if (button && button.isConnected) button.removeAttribute("aria-disabled");
    refreshing = false;
  }
}

document.addEventListener("click", (event) => {
  const clickedCard = event.target instanceof Element ? event.target.closest(".listing") : null;
  if (clickedCard) {
    selectListingCard(clickedCard);
  }

  if (!isPlainPrimaryClick(event)) return;

  const trackTab = event.target.closest(".track-tabs a.track-tab");
  if (trackTab) {
    event.preventDefault();
    loadListingsView(trackTab.getAttribute("href"), { pushState: true, syncForm: true });
    return;
  }

  const loadMore = event.target.closest("#load-more");
  if (loadMore) {
    event.preventDefault();
    handleLoadMore(loadMore);
    return;
  }

  const shuffleLink = event.target.closest(".shuffle-button");
  if (shuffleLink) {
    event.preventDefault();
    loadListingsView(shuffleLink.getAttribute("href"), { pushState: true });
    return;
  }

  const resetLink = event.target.closest("form.filters .actions a");
  if (resetLink) {
    event.preventDefault();
    const filterForm = resetLink.closest("form.filters");
    if (filterForm) {
      syncFilterControls(filterForm, new URLSearchParams());
    }
    loadListingsView(resetLink.getAttribute("href"), { pushState: true, syncForm: true });
    return;
  }

  const sourceFilterBtn = event.target.closest(".sources-filter button");
  if (sourceFilterBtn) {
    event.preventDefault();
    const filterBar = sourceFilterBtn.closest(".sources-filter");
    if (filterBar) {
      setActiveSourceFilterButton(filterBar, sourceFilterBtn);
    }
    applySourcesFilter();
  }
});

document.addEventListener("input", (event) => {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  if (target.id === "source-search" || target.closest(".sources-filter")) {
    applySourcesFilter();
  }
});

document.addEventListener("auxclick", (event) => {
  if (event.button !== 1) return;
  const clickedCard = event.target instanceof Element ? event.target.closest(".listing") : null;
  if (clickedCard) {
    selectListingCard(clickedCard);
  }
});

document.addEventListener("change", (event) => {
  const target = event.target;
  if (target instanceof HTMLInputElement && target.classList.contains("resume-file-input")) {
    handleResumeFileUpload(target);
    return;
  }
  if (!(target instanceof HTMLSelectElement)) return;
  const form = target.closest("form.filters");
  if (!form) return;
  loadListingsView(buildFilterUrl(form, { explicitSort: target.name === "sort" }), {
    pushState: true,
    syncForm: true,
  });
});

document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement)) return;

  if (form.matches("form.filters")) {
    event.preventDefault();
    loadListingsView(buildFilterUrl(form, { explicitSort: false }), {
      pushState: true,
      syncForm: true,
    });
    return;
  }

  const actionPath = form.getAttribute("action");
  if (actionPath === "/applied" || actionPath === "/save" || actionPath === "/dismiss") {
    const card = form.closest(".listing");
    if (card) {
      event.preventDefault();
      handleListingAction(form, card, event.submitter);
    }
    return;
  }

  if (actionPath === "/resume" && form.closest("#resume")) {
    event.preventDefault();
    handleResumeSubmit(form, event.submitter);
    return;
  }

  if (actionPath === "/resume/upload" && form.closest("#resume")) {
    event.preventDefault();
    handleResumeSlotClear(form, event.submitter);
    return;
  }

  if (actionPath === "/refresh") {
    event.preventDefault();
    handleRefreshSubmit(form, event.submitter);
  }
});

window.addEventListener("popstate", () => {
  if (!document.querySelector("#listings-section")) return;
  loadListingsView(window.location.pathname + window.location.search, {
    pushState: false,
    syncForm: true,
  });
});

document.addEventListener("DOMContentLoaded", () => {
  const searchInput = document.querySelector("#sources .sources-filter #source-search");
  if (searchInput && searchInput.value.trim()) {
    applySourcesFilter();
  }
});
