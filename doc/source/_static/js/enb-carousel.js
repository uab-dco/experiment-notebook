/* Front page: the buttons of the banner select a panel (a carousel); each carousel has arrows, dots and swipe.
   There is no autoplay: the slides change only when the reader asks. Without JavaScript the first panel can be scrolled. */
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
        var state = {current: 0};

        slides.forEach(function (slide, i) {
            var dot = document.createElement("button");
            dot.type = "button";
            dot.setAttribute("aria-label", "Show example " + (i + 1));
            dot.addEventListener("click", function () { show(i); });
            dots.appendChild(dot);
        });
        // The controls go to the top, on both sides of the title of the slide that is shown (with the dots under it)
        var controls = carousel.querySelector(".enb-controls");
        var prev = carousel.querySelector(".enb-prev");
        var next = carousel.querySelector(".enb-next");
        var head = document.createElement("div");
        head.className = "enb-head";
        var middle = document.createElement("div");
        middle.className = "enb-head-middle";
        var headTitle = document.createElement("div");
        headTitle.className = "enb-head-title";
        middle.appendChild(headTitle);
        middle.appendChild(dots);
        head.appendChild(prev);
        head.appendChild(middle);
        head.appendChild(next);
        carousel.insertBefore(head, track);
        if (controls) { controls.parentNode.removeChild(controls); }
        carousel.classList.add("enb-head-on");
        function mark() {
            Array.prototype.forEach.call(dots.children, function (dot, i) {
                dot.className = i === state.current ? "enb-dot-active" : "";
            });
            var title = slides[state.current] && slides[state.current].querySelector(".enb-slide-title");
            headTitle.textContent = title ? title.textContent : "";
        }
        function show(i) {
            state.current = (i + slides.length) % slides.length;
            track.scrollTo({left: state.current * track.clientWidth, behavior: reduceMotion ? "auto" : "smooth"});
            mark();
        }
        track.addEventListener("scroll", function () {
            var i = Math.round(track.scrollLeft / Math.max(1, track.clientWidth));
            if (i !== state.current && track.clientWidth > 0) { state.current = i; mark(); }
        });
        carousel.querySelector(".enb-prev").addEventListener("click", function () { show(state.current - 1); });
        carousel.querySelector(".enb-next").addEventListener("click", function () { show(state.current + 1); });
        carousels[panel.getAttribute("data-panel")] = {panel: panel, track: track, state: state, show: show};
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
            }
        });
    }
    features.forEach(function (feature) {
        feature.addEventListener("click", function () { select(feature.getAttribute("data-panel")); });
    });
    // All the panels are as tall as the tallest one, so the left block stays where it is whichever button is selected
    function equalize() {
        var tallest = 0;
        panels.forEach(function (panel) {
            var shown = panel.classList.contains("enb-panel-active");
            panel.style.minHeight = "";
            if (!shown) { panel.style.display = "block"; panel.style.visibility = "hidden"; }
            tallest = Math.max(tallest, panel.offsetHeight);
            if (!shown) { panel.style.display = ""; panel.style.visibility = ""; }
        });
        panels.forEach(function (panel) { panel.style.minHeight = tallest + "px"; });
    }
    window.addEventListener("load", equalize);
    window.addEventListener("resize", equalize);
    // Left and right arrow keys move the carousel of the selected panel
    document.addEventListener("keydown", function (event) {
        if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) { return; }
        var target = event.target;
        if (target && (/^(input|textarea|select)$/i.test(target.tagName) || target.isContentEditable)) { return; }
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") { return; }
        var active = Object.keys(carousels).map(function (k) { return carousels[k]; })
            .filter(function (c) { return c.panel.classList.contains("enb-panel-active"); })[0];
        if (!active) { return; }
        active.show(active.state.current + (event.key === "ArrowRight" ? 1 : -1));
        event.preventDefault();
    });
    document.body.classList.add("enb-js");
    var wanted = (window.location.hash || "").replace("#", "");
    if (features.length) {
        select(carousels[wanted] ? wanted : features[0].getAttribute("data-panel"));
        equalize();
    }
});
