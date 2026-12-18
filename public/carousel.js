(() => {
  const root = document.querySelector("[data-carousel]");
  if (!root) return;
  const slides = [...root.querySelectorAll(".carousel-slide")];
  const dots = [...root.querySelectorAll(".carousel-dot")];
  const arrows = {
    prev: root.querySelector(".carousel-arrow.prev"),
    next: root.querySelector(".carousel-arrow.next"),
  };
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const AUTOPLAY_MS = 3000;
  let index = 0;
  let timer = null;

  const show = (next) => {
    index = (next + slides.length) % slides.length;
    slides.forEach((slide, i) => {
      slide.classList.toggle("is-active", i === index);
      slide.setAttribute("aria-hidden", i === index ? "false" : "true");
    });
    dots.forEach((dot, i) => {
      dot.classList.toggle("is-active", i === index);
      dot.setAttribute("aria-current", i === index ? "true" : "false");
    });
  };

  const stop = () => {
    if (timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  };

  const start = () => {
    stop();
    if (reducedMotion.matches || document.hidden || slides.length < 2) return;
    timer = setInterval(() => show(index + 1), AUTOPLAY_MS);
  };

  const go = (next) => {
    show(next);
    start(); // a manual move restarts the wait instead of being overridden right after
  };

  arrows.prev.addEventListener("click", () => go(index - 1));
  arrows.next.addEventListener("click", () => go(index + 1));
  dots.forEach((dot, i) => dot.addEventListener("click", () => go(i)));
  root.addEventListener("keydown", (event) => {
    if (event.key === "ArrowLeft") go(index - 1);
    if (event.key === "ArrowRight") go(index + 1);
  });

  // Pause while the visitor is looking at or interacting with the carousel.
  root.addEventListener("mouseenter", stop);
  root.addEventListener("mouseleave", start);
  root.addEventListener("focusin", stop);
  root.addEventListener("focusout", (event) => {
    if (!root.contains(event.relatedTarget)) start();
  });
  document.addEventListener("visibilitychange", () => (document.hidden ? stop() : start()));
  reducedMotion.addEventListener?.("change", start);

  show(index);
  start();
})();
