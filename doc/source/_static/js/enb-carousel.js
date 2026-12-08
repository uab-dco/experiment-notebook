/* Front page: the buttons of the banner select a panel (a carousel); each carousel has arrows, dots and swipe.
   The autoplay of a carousel stops for good when the reader uses it. Without JavaScript the first panel can be scrolled. */
document.addEventListener("DOMContentLoaded", function () {
    var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var panels = Array.prototype.slice.call(document.querySelectorAll(".enb-panel"));
    var features = Array.prototype.slice.call(document.querySelectorAll(".enb-feature"));
    var carousels = {};

    panels.forEach(function (panel) {
        var carousel = panel.querySelector(".enb-carousel");
        var track = carousel.querySelector(".enb-slides");
        var slides = Array.prototype.slice.call(track.children);
        var dots = carousel.querySelector(".enb-dots");
        var state = {current: 0, timer: null, interacted: false};

        slides.forEach(function (slide, i) {
            var dot = document.createElement("button");
            dot.type = "button";
            dot.setAttribute("aria-label", "Show example " + (i + 1));
            dot.addEventListener("click", function () { stop(); show(i); });
            dots.appendChild(dot);
        });
        function mark() {
            Array.prototype.forEach.call(dots.children, function (dot, i) {
                dot.className = i === state.current ? "enb-dot-active" : "";
            });
        }
        function show(i) {
            state.current = (i + slides.length) % slides.length;
            track.scrollTo({left: state.current * track.clientWidth, behavior: reduceMotion ? "auto" : "smooth"});
            mark();
        }
        function pause() { clearInterval(state.timer); state.timer = null; }
        function stop() { state.interacted = true; pause(); }
        function play() {
            if (reduceMotion || state.timer || state.interacted) { return; }
            state.timer = setInterval(function () { show(state.current + 1); }, 6000);
        }
        track.addEventListener("scroll", function () {
            var i = Math.round(track.scrollLeft / Math.max(1, track.clientWidth));
            if (i !== state.current && track.clientWidth > 0) { state.current = i; mark(); }
        });
        carousel.querySelector(".enb-prev").addEventListener("click", function () { stop(); show(state.current - 1); });
        carousel.querySelector(".enb-next").addEventListener("click", function () { stop(); show(state.current + 1); });
        ["pointerdown", "touchstart", "keydown", "wheel"].forEach(function (name) {
            carousel.addEventListener(name, stop, {passive: true});
        });
        carousel.addEventListener("mouseenter", pause);
        carousel.addEventListener("mouseleave", play);
        carousels[panel.getAttribute("data-panel")] = {panel: panel, track: track, state: state, show: show, play: play, pause: pause};
        mark();
    });

    function select(key) {
        features.forEach(function (feature) {
            feature.classList.toggle("enb-feature-active", feature.getAttribute("data-panel") === key);
        });
        Object.keys(carousels).forEach(function (k) {
            var c = carousels[k];
            var active = k === key;
            c.panel.classList.toggle("enb-panel-active", active);
            if (active) {
                c.state.current = 0;
                c.track.scrollTo({left: 0, behavior: "auto"});
                c.show(0);
                c.play();
            } else {
                c.pause();
            }
        });
    }
    features.forEach(function (feature) {
        feature.addEventListener("click", function () { select(feature.getAttribute("data-panel")); });
    });
    document.body.classList.add("enb-js");
    var wanted = (window.location.hash || "").replace("#", "");
    if (features.length) {
        select(carousels[wanted] ? wanted : features[0].getAttribute("data-panel"));
    }
});
