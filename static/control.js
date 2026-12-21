// График и карточка показателей: наведение показывает менеджера, клик закрепляет, Esc или повторный клик сбрасывает.
const detail = document.getElementById("detail");

if (detail) {
  const cols = [...document.querySelectorAll(".col")];
  const ring = detail.querySelector(".ring");
  let pinned = null;

  const show = (source) => {
    for (const el of detail.querySelectorAll("[data-f]")) el.textContent = source.dataset[el.dataset.f];
    ring.style.setProperty("--p", source.dataset.ring);
    for (const col of cols) {
      col.setAttribute("aria-pressed", col === pinned);
      col.classList.toggle("dim", source !== detail && col !== source);
      document.getElementById(col.dataset.row).classList.toggle("marked", col === source);
    }
  };
  const reset = () => show(pinned || detail);

  for (const col of cols) {
    col.addEventListener("pointerenter", (e) => e.pointerType === "mouse" && show(col));
    col.addEventListener("pointerleave", reset);
    col.addEventListener("click", () => {
      pinned = pinned === col ? null : col;
      reset();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { pinned = null; reset(); }
  });
}
