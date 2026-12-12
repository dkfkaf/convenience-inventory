const root = document.currentScript.dataset.root;
const prefix = root.slice(0, -"/products".length);
const legacy = /^#(\/(?:products|promotions)(?:\/[1-9]\d*)?|\/(?:sales|risks|waste|movements))(\?[^#]*)?$/.exec(location.hash);
if (location.pathname === root && legacy) {
  location.replace(prefix + legacy[1] + (legacy[2] ?? ""));
}

// HTML forms remain usable with the browser's submit buttons.
const lotExpiry = document.querySelector("#expiry_kind");
if (lotExpiry) {
  const date = document.querySelector("#expires_on");
  const updateExpiry = () => {
    date.disabled = lotExpiry.value === "none";
    date.required = !date.disabled;
    date.closest(".field").hidden = date.disabled;
  };
  lotExpiry.addEventListener("change", updateExpiry);
  updateExpiry();
}

const saleProduct = document.querySelector("#sale-product");
if (saleProduct) {
  const availability = document.querySelector("#sale-availability");
  const updateAvailability = () => {
    const stock = saleProduct.selectedOptions[0]?.dataset.stock;
    availability.hidden = stock === undefined;
    availability.querySelector("strong").textContent = stock ?? "";
  };
  saleProduct.addEventListener("change", updateAvailability);
}
