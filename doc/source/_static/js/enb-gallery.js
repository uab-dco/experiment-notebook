/* Small image galleries inside the manual pages (e.g. the same plot in several styles): the arrows are at the top, on
   both sides of the caption of the image that is shown. Nothing changes by itself. Without JavaScript all the images
   are listed one after the other. */
document.addEventListener("DOMContentLoaded", function () {
    Array.prototype.forEach.call(document.querySelectorAll(".enb-gallery"), function (gallery) {
        var items = Array.prototype.slice.call(gallery.querySelectorAll(".enb-gallery-item"));
        if (items.length < 2) { return; }
        var current = 0;
        var head = document.createElement("div");
        head.className = "enb-gallery-head";
        var prev = document.createElement("button");
        prev.type = "button"; prev.className = "enb-prev"; prev.setAttribute("aria-label", "Previous"); prev.textContent = "❮";
        var next = document.createElement("button");
        next.type = "button"; next.className = "enb-next"; next.setAttribute("aria-label", "Next"); next.textContent = "❯";
        var caption = document.createElement("div");
        caption.className = "enb-gallery-caption";
        head.appendChild(prev); head.appendChild(caption); head.appendChild(next);
        gallery.insertBefore(head, gallery.firstChild);
        gallery.classList.add("enb-gallery-on");

        function show(index) {
            current = (index + items.length) % items.length;
            items.forEach(function (item, i) { item.style.display = i === current ? "block" : "none"; });
            var title = items[current].querySelector(".enb-gallery-title");
            caption.textContent = (current + 1) + " / " + items.length + ": " + (title ? title.textContent : "");
        }
        prev.addEventListener("click", function () { show(current - 1); });
        next.addEventListener("click", function () { show(current + 1); });
        gallery.addEventListener("keydown", function (event) {
            if (event.key === "ArrowLeft") { show(current - 1); } else if (event.key === "ArrowRight") { show(current + 1); }
        });
        show(0);
    });
});
