// The value under the pointer. Every number is also in the tables, so the page works without this.
const tip = document.getElementById("tip");
document.addEventListener("pointerover", (e) => {
  const text = e.target.dataset && e.target.dataset.tip;
  tip.hidden = !text;
  if (text) tip.textContent = text;
});
document.addEventListener("pointermove", (e) => {
  if (tip.hidden) return;
  const x = Math.min(e.clientX + 12, innerWidth - tip.offsetWidth - 8);
  tip.style.left = Math.max(8, x) + "px";
  tip.style.top = Math.max(8, e.clientY - tip.offsetHeight - 10) + "px";
});
