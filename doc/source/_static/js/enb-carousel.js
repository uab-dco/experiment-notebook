/* Carousel of the front page: horizontal scroll-snap slides with arrows, dots and a slow autoplay.
   Without JavaScript the slides can still be scrolled (touch, trackpad, keyboard). */
document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll(".enb-carousel").forEach(function (carousel) {
        var track = carousel.querySelector(".enb-slides");
        var slides = Array.prototype.slice.call(track.children);
        var dots = carousel.querySelector(".enb-dots");
        var current = 0, timer = null, interacted = false;
        var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

        slides.forEach(function (slide, i) {
            var dot = document.createElement("button");
            dot.type = "button";
            dot.setAttribute("aria-label", "Show figure " + (i + 1));
            dot.addEventListener("click", function () { interacted = true; show(i); });
            dots.appendChild(dot);
        });

        function show(i) {
            current = (i + slides.length) % slides.length;
            track.scrollTo({left: current * track.clientWidth, behavior: reduceMotion ? "auto" : "smooth"});
            mark();
        }
        function mark() {
            Array.prototype.forEach.call(dots.children, function (dot, i) {
                dot.className = i === current ? "enb-dot-active" : "";
            });
        }
        track.addEventListener("scroll", function () {
            var i = Math.round(track.scrollLeft / Math.max(1, track.clientWidth));
            if (i !== current) { current = i; mark(); }
        });
        carousel.querySelector(".enb-prev").addEventListener("click", function () { interacted = true; show(current - 1); });
        carousel.querySelector(".enb-next").addEventListener("click", function () { interacted = true; show(current + 1); });

        function play() {
            if (reduceMotion || timer) { return; }
            timer = setInterval(function () { if (!interacted) { show(current + 1); } }, 4500);
        }
        function pause() { clearInterval(timer); timer = null; }
        /* Any click, touch, key or swipe on the carousel stops the autoplay for good. */
        function stop() { interacted = true; pause(); }
        ["pointerdown", "touchstart", "keydown", "wheel"].forEach(function (name) {
            carousel.addEventListener(name, stop, {passive: true});
        });
        carousel.addEventListener("mouseenter", pause);
        carousel.addEventListener("mouseleave", function () { if (!interacted) { play(); } });
        mark();
        play();
    });
});
