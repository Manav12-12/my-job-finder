const results = document.querySelector("#listing-results");
const status = document.querySelector("#page-status");
let loading = false;

document.addEventListener("click", async (event) => {
  const link = event.target.closest("#load-more");
  if (!link || event.defaultPrevented || event.button !== 0 ||
      event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (loading) return;

  loading = true;
  link.setAttribute("aria-disabled", "true");
  results.setAttribute("aria-busy", "true");
  status.textContent = "Loading listings…";

  try {
    const response = await fetch(link.href);
    if (!response.ok) throw new Error("Listing request failed");
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    const nextResults = page.querySelector("#listing-results");
    if (!nextResults) throw new Error("Listing page missing");
    const cards = Array.from(nextResults.children);
    const next = page.querySelector("#load-more");
    const keepFocus = document.activeElement === link || document.activeElement === document.body;

    results.append(...cards);
    if (next) link.href = next.getAttribute("href");
    else link.remove();
    results.removeAttribute("aria-busy");
    status.textContent = cards.length
      ? `${cards.length} more ${cards.length === 1 ? "listing" : "listings"} loaded.`
      : "No more listings.";
    if (keepFocus) (cards[0]?.querySelector("h3") ?? status).focus();
  } catch {
    status.textContent = "Could not load listings. Activate Load more to retry.";
  } finally {
    link.removeAttribute("aria-disabled");
    results.removeAttribute("aria-busy");
    loading = false;
  }
});
