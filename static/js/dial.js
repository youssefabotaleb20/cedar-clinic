/* The trunk-slice dial: a cedar cross-section that is also a clock face.
   Each ring is one doctor, the angle is the time of day, and each blue mark is a
   free time as long as the visit. Plain SVG, no libraries. */
(function () {
  "use strict";

  var NS = "http://www.w3.org/2000/svg";
  var HALF_DAY = 720;
  var uid = 0;

  function el(name, attrs, parent) {
    var node = document.createElementNS(NS, name);
    for (var key in attrs) node.setAttribute(key, attrs[key]);
    if (parent) parent.appendChild(node);
    return node;
  }

  function minutes(time) {
    var parts = time.split(":");
    return parts[0] * 60 + +parts[1];
  }

  function angle(mins) {
    return ((mins % HALF_DAY) / HALF_DAY) * 360;
  }

  // Real rings aren't circles. The same gentle wobble at every radius keeps them nested.
  function radius(r, deg) {
    var a = (deg * Math.PI) / 180;
    return r * (1 + 0.013 * Math.sin(2 * a + 0.6) + 0.009 * Math.sin(3 * a + 2.1) + 0.004 * Math.sin(7 * a + 1));
  }

  function point(r, deg) {
    var a = ((deg - 90) * Math.PI) / 180;
    var R = radius(r, deg);
    return (R * Math.cos(a)).toFixed(1) + " " + (R * Math.sin(a)).toFixed(1);
  }

  function arc(r, from, to) {
    var steps = Math.max(2, Math.ceil(Math.abs(to - from) / 3));
    var d = "M";
    for (var i = 0; i <= steps; i++) d += (i ? "L" : "") + point(r, from + ((to - from) * i) / steps);
    return d;
  }

  function ring(r) {
    return arc(r, 0, 360) + "Z";
  }

  /* The bare slice: bark, pale outer wood, dark heartwood and growth lines. */
  function drawWood(svg, bark) {
    var wood = el("g", { class: "wood" }, svg);
    var edge = bark - 4;
    var layers = [["bark", 292], ["sap", bark], ["mid", edge * 0.74], ["heart", edge * 0.42]];
    layers.forEach(function (layer, i) {
      el("path", { class: "wood-" + layer[0], d: ring(layer[1]), style: "--i:" + (layers.length - i) }, wood);
    });
    for (var r = 20, i = 0; r < edge; r += 9 + 6 * Math.abs(Math.sin(i * 1.7)), i++) {
      el("path", { class: "wood-line", d: ring(r), style: "--i:" + (r / edge) * 5 }, wood);
    }
    return wood;
  }

  /* The longest stretch of the clock with no free time on any ring, as [start, end] in degrees. */
  function widestGap(spans) {
    if (!spans.length) return null;
    spans.sort(function (a, b) { return a[0] - b[0]; });
    var best = [0, 0];
    var reach = spans[0][1];
    for (var i = 1; i <= spans.length; i++) {
      var next = i < spans.length ? spans[i][0] : spans[0][0] + 360;
      if (next - reach > best[1] - best[0]) best = [reach, next];
      if (i < spans.length) reach = Math.max(reach, spans[i][1]);
    }
    return best;
  }

  /**
   * options.rings   [{label, minutes}] from the middle outwards
   * options.days    [[["09:00", ...] per ring] per day]
   * options.compact bigger numerals for small sizes
   * options.bare    no numerals or readout (the thumbnails)
   * options.slider  one keyboard stop, arrow keys step through the free times
   * options.onPick(ringIndex, time), options.onEnter()
   */
  function Dial(root, options) {
    var id = "dial" + ++uid;
    var rings = options.rings;
    var days = options.days;
    var bark = options.bare ? 262 : options.compact ? 232 : 256;
    var inner = options.bare || options.compact ? 0 : 128;
    var outer = bark - 26;
    var gap = rings.length > 1 ? Math.min(34, (outer - inner) / (rings.length - 1)) : 0;
    var width = rings.length > 1 ? Math.min(17, gap * 0.62) : options.bare ? 64 : 34;
    var day = 0;
    var picked = null;
    var turn = 0;

    var svg = el("svg", { viewBox: "-300 -300 600 600", focusable: "false", "aria-hidden": "true" });
    root.textContent = "";
    root.appendChild(svg);
    root.classList.toggle("is-compact", !!options.compact);

    function ringRadius(i) {
      if (rings.length === 1) return options.bare ? 170 : options.compact ? 168 : 200;
      return outer - gap * (rings.length - 1 - i);
    }

    // The face shows twelve hours, starting early enough for the first free time.
    var all = [];
    days.forEach(function (d) { d.forEach(function (s) { s.forEach(function (t) { all.push(minutes(t)); }); }); });
    var firstHour = 9;
    if (all.length) {
      var low = Math.floor(Math.min.apply(null, all) / 60);
      var high = Math.floor(Math.max.apply(null, all) / 60);
      firstHour = low < 9 ? low : high >= 21 ? Math.min(low, high - 11) : 9;
    }
    function onFace(time) {
      var m = minutes(time);
      return m >= firstHour * 60 && m < firstHour * 60 + HALF_DAY;
    }

    var wood = drawWood(svg, bark);
    rings.forEach(function (r, i) {
      if (!options.bare) el("path", { class: "track", d: ring(ringRadius(i)), style: "--i:" + (i + 1) }, wood);
    });

    if (!options.bare) {
      var numerals = el("g", { class: "numerals" }, svg);
      for (var h = firstHour; h < firstHour + 12; h++) {
        var at = point((bark + 292) / 2, angle(h * 60)).split(" ");
        el("text", { x: at[0], y: at[1], dy: ".35em" }, numerals).textContent = h % 24;
      }
    }

    if (rings.length > 1 && rings.length < 8) {
      var spans = [];
      days.forEach(function (d) {
        d.forEach(function (slots, i) {
          slots.filter(onFace).forEach(function (t) {
            var a = angle(minutes(t));
            spans.push([a, a + rings[i].minutes / 2]);
          });
        });
      });
      var free = widestGap(spans);
      // Names sit in the clinic's long break. No break wide enough, no names: the readout has them.
      if (free && free[1] - free[0] > 80) {
        var middle = ((free[0] + free[1]) / 2) % 360;
        var flip = middle > 110 && middle < 250;
        // Halos go in their own layer: on one element, each letter's halo would cut into the letter before it.
        var halos = el("g", { class: "ring-halos" }, svg);
        var labels = el("g", { class: "ring-labels" }, svg);
        rings.forEach(function (r, i) {
          var from = free[0] + 5, to = free[1] - 5;
          el("path", { id: id + "-" + i, d: flip ? arc(ringRadius(i), to, from) : arc(ringRadius(i), from, to), fill: "none" }, labels);
          [halos, labels].forEach(function (layer) {
            var text = el("text", { dy: ".34em" }, layer);
            el("textPath", { href: "#" + id + "-" + i }, text).textContent = r.label;
          });
        });
      }
    }

    var marks = el("g", { class: "marks" }, svg);
    var hand = el("g", { class: "hand" }, svg);
    var line = el("line", { x1: 0, x2: 0 }, hand);
    var readout = options.bare ? null : el("text", { class: "readout", y: 0, dy: ".34em" }, svg);

    function slots() {
      var list = [];
      days[day].forEach(function (times, i) {
        times.filter(onFace).forEach(function (t) { list.push({ ring: i, time: t, at: minutes(t) }); });
      });
      return list.sort(function (a, b) { return a.at - b.at || a.ring - b.ring; });
    }

    function drawMarks() {
      marks.textContent = "";
      slots().forEach(function (s) {
        var from = angle(s.at);
        el("path", {
          class: "mark-free",
          d: arc(ringRadius(s.ring), from + 0.9, from + rings[s.ring].minutes / 2 - 0.9),
          "stroke-width": width,
          "data-key": s.ring + " " + s.time,
          style: "--d:" + (((from - angle(firstHour * 60) + 360) % 360) / 360).toFixed(3),
        }, marks);
      });
    }

    function mark(ringIndex, time, name) {
      marks.querySelectorAll("." + name).forEach(function (n) { n.classList.remove(name); });
      var node = time && marks.querySelector('[data-key="' + ringIndex + " " + time + '"]');
      if (node) node.classList.add(name);
    }

    function pick(ringIndex, time, silent) {
      picked = time ? { ring: ringIndex, time: time } : null;
      mark(ringIndex, time, "is-picked");
      svg.querySelectorAll(".ring-labels text").forEach(function (n, i) { n.classList.toggle("is-picked", !!picked && i === ringIndex); });
      hand.classList.toggle("is-on", !!picked);
      if (readout) readout.textContent = time || "";
      if (!picked) return;
      var target = angle(minutes(time)) + rings[ringIndex].minutes / 4;
      turn += ((((target - turn) % 360) + 540) % 360) - 180; // the short way round
      hand.style.transform = "rotate(" + turn + "deg)";
      line.setAttribute("y1", options.compact ? -76 : -92);
      line.setAttribute("y2", -(radius(ringRadius(ringIndex), target) - width / 2));
      if (options.slider) {
        var list = slots();
        root.setAttribute("aria-valuemax", list.length - 1);
        root.setAttribute("aria-valuenow", list.findIndex(function (s) { return s.ring === ringIndex && s.time === time; }));
        root.setAttribute("aria-valuetext", time + ", " + (rings[ringIndex].name || rings[ringIndex].label));
      }
      if (!silent && options.onPick) options.onPick(ringIndex, time);
    }

    // Snap to the nearest ring, then the nearest free time on it, so small marks are easy to hit.
    function nearest(event) {
      var box = svg.getBoundingClientRect();
      var x = ((event.clientX - box.left) / box.width) * 600 - 300;
      var y = ((event.clientY - box.top) / box.height) * 600 - 300;
      var r = Math.hypot(x, y);
      if (r < ringRadius(0) - 40 || r > 292) return null;
      var deg = ((Math.atan2(y, x) * 180) / Math.PI + 450) % 360;
      var best = null, score = 30;
      slots().forEach(function (s) {
        var off = Math.abs(((angle(s.at) + rings[s.ring].minutes / 4 - deg + 540) % 360) - 180);
        var distance = off + (Math.abs(r - ringRadius(s.ring)) / (gap || 60)) * 12;
        if (distance < score) { score = distance; best = s; }
      });
      return best;
    }

    if (options.onPick) {
      root.classList.add("is-live");
      var take = function (event) {
        var s = nearest(event);
        if (s && !(picked && picked.ring === s.ring && picked.time === s.time)) pick(s.ring, s.time);
      };
      svg.addEventListener("click", take);
      svg.addEventListener("pointermove", function (event) {
        if (event.pointerType === "touch") return; // leave the finger to scroll the page
        if (event.buttons & 1) return take(event);
        var s = nearest(event);
        svg.style.cursor = s ? "pointer" : "";
        mark(s && s.ring, s && s.time, "is-near");
      });
      svg.addEventListener("pointerleave", function () { mark(null, null, "is-near"); });
    }

    if (options.slider) {
      root.setAttribute("role", "slider");
      root.setAttribute("tabindex", "0");
      root.setAttribute("aria-label", "Free times");
      root.setAttribute("aria-valuemin", "0");
      root.addEventListener("keydown", function (event) {
        var list = slots();
        var now = picked ? list.findIndex(function (s) { return s.ring === picked.ring && s.time === picked.time; }) : -1;
        var step = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1, PageUp: 5, PageDown: -5 }[event.key];
        var next = event.key === "Home" ? 0 : event.key === "End" ? list.length - 1 : step ? now + step : null;
        if (event.key === "Enter" && options.onEnter) return options.onEnter();
        if (next === null || !list.length) return;
        event.preventDefault();
        var s = list[Math.max(0, Math.min(list.length - 1, next))];
        pick(s.ring, s.time);
      });
    }

    drawMarks();

    this.pick = pick;
    this.first = function () { return slots()[0]; };
    this.showDay = function (index) { day = index; drawMarks(); };
    this.replay = function () {
      var kept = picked;
      drawMarks();
      if (!kept) return;
      hand.style.transition = "none";
      turn = angle(firstHour * 60);
      hand.style.transform = "rotate(" + turn + "deg)";
      hand.getBoundingClientRect(); // commit the start position before turning back
      hand.style.transition = "";
      pick(kept.ring, kept.time, true);
    };
  }

  /* Only the wood, for decoration. */
  Dial.wood = function (root) {
    var svg = el("svg", { viewBox: "-300 -300 600 600", focusable: "false" }, root);
    drawWood(svg, 268);
  };

  window.Dial = Dial;
})();
