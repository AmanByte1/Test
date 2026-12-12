/* Renders the product page entirely from JSON — no product content is hard-coded.
 * Usage: open index.html (any static server or file://), or index.html?product=hazelnut
 * which loads data/product-hazelnut.json instead of product-classic.json.
 */

const params = new URLSearchParams(location.search);
const productFile = params.get("product") || "classic";

function esc(s) {
  return String(s).replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function stars(rating) {
  const full = Math.round(rating);
  return "★".repeat(full) + "☆".repeat(5 - full);
}

async function loadJSON(path) {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  return res.json();
}

function renderBanner(offer) {
  const el = document.getElementById("offer-banner");
  if (!offer || !offer.enabled) return;
  const today = new Date().toISOString().slice(0, 10); // YYYY-MM-DD, UTC
  // Banner hides itself automatically outside the configured dates.
  if (today < offer.start_date || today > offer.end_date) return;
  el.innerHTML =
    `${esc(offer.text)}${offer.code ? `<span class="code">${esc(offer.code)}</span>` : ""}` +
    (offer.subtext ? `<span class="sub">${esc(offer.subtext)}</span>` : "");
  el.style.background = offer.color || "#4a2c1a";
  el.hidden = false;
}

function renderProduct(p) {
  const discount = Math.round((1 - p.price / p.mrp) * 100);
  document.getElementById("product").innerHTML = `
    <div class="hero">
      <div class="emoji">${esc(p.image_emoji)}</div>
      <h1>${esc(p.name)}</h1>
      <div class="variant">${esc(p.variant)}</div>
      <p class="tagline">${esc(p.tagline)}</p>
    </div>

    <div class="price-row">
      <span class="price">${p.currency}${p.price}</span>
      <span class="mrp">${p.currency}${p.mrp}</span>
      <span class="save">${discount}% off</span>
    </div>
    <div class="rating"><span class="stars">${stars(p.rating_avg)}</span>
      ${p.rating_avg} (${p.review_count.toLocaleString()} reviews)</div>

    <button class="buy-btn">Add to Cart — ${p.currency}${p.price}</button>

    <section>
      <h2>Why you'll love it</h2>
      <ul class="benefits">${p.benefits.map(b => `<li>${esc(b)}</li>`).join("")}</ul>
    </section>

    <section>
      <h2>Ingredients</h2>
      <div class="ingredients">${esc(p.ingredients)}</div>
    </section>

    <section>
      <h2>How to serve</h2>
      <div class="how-to">${esc(p.how_to_serve)}</div>
    </section>

    <section class="faq">
      <h2>FAQs</h2>
      ${p.faqs.map(f => `<details><summary>${esc(f.q)}</summary><p>${esc(f.a)}</p></details>`).join("")}
    </section>

    <section>
      <h2>Reviews</h2>
      ${p.reviews.map(r => `
        <div class="review">
          <span class="who">${esc(r.name)}</span>
          <span class="stars">${stars(r.rating)}</span>
          <p>${esc(r.text)}</p>
        </div>`).join("")}
    </section>`;
}

(async () => {
  try {
    const [product, offer] = await Promise.all([
      loadJSON(`data/product-${productFile}.json`),
      loadJSON("data/offer.json"),
    ]);
    renderBanner(offer);
    renderProduct(product);
    document.title = `Daily Brew — ${product.name}`;
  } catch (err) {
    document.getElementById("product").innerHTML =
      `<p class="loading">Could not load product: ${esc(err.message)}</p>`;
  }
})();
