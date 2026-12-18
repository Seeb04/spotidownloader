(() => {
  const root = document.querySelector("[data-carousel]");
  if (!root) return;
  const slides = [...root.querySelectorAll(".carousel-slide")];
  const dots = [...root.querySelectorAll(".carousel-dot")];
  const arrows = {
    prev: root.querySelector(".carousel-arrow.prev"),
    next: root.querySelector(".carousel-arrow.next"),
  };
  let index = 0;

  const show = (next) => {
    index = (next + slides.length) % slides.length;
    slides.forEach((slide, i) => slide.classList.toggle("is-active", i === index));
    dots.forEach((dot, i) => {
      dot.classList.toggle("is-active", i === index);
      dot.setAttribute("aria-current", i === index ? "true" : "false");
    });
  };

  arrows.prev.addEventListener("click", () => show(index - 1));
  arrows.next.addEventListener("click", () => show(index + 1));
  dots.forEach((dot, i) => dot.addEventListener("click", () => show(i)));
  root.addEventListener("keydown", (event) => {
    if (event.key === "ArrowLeft") show(index - 1);
    if (event.key === "ArrowRight") show(index + 1);
  });
})();
