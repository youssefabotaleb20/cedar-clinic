(function () {
  "use strict";

  var $ = function (selector, root) { return (root || document).querySelector(selector); };
  var $$ = function (selector, root) { return Array.prototype.slice.call((root || document).querySelectorAll(selector)); };
  var still = window.matchMedia("(prefers-reduced-motion: reduce)");

  /* Home: the big dial, the day buttons and the button that carries the pick over. */
  var homeDial = null;
  (function () {
    var source = $("#dial-data");
    var root = $("[data-home-dial] [data-dial]");
    if (!source || !root) return;
    var data = JSON.parse(source.textContent);
    var link = $("[data-pick-link]");
    var day = 0;

    homeDial = new Dial(root, {
      rings: data.doctors.map(function (d) { return { label: d.specialty, name: d.name + ", " + d.specialty, minutes: d.minutes }; }),
      days: data.days.map(function (d) { return d.slots; }),
      slider: true,
      onPick: show,
      onEnter: function () { link.click(); },
    });

    function show(ring, time) {
      var doctor = data.doctors[ring];
      $("[data-pick-who]").textContent = doctor.name;
      $("[data-pick-what]").textContent = doctor.specialty + ", " + doctor.minutes + " minutes, " + data.days[day].long;
      link.textContent = "Book " + time;
      link.href = doctor.url + "?date=" + data.days[day].date + "&time=" + time;
    }

    function choose(index) {
      day = index;
      buttons.forEach(function (b, i) { b.setAttribute("aria-pressed", i === index); });
      homeDial.showDay(index);
      var first = homeDial.first();
      if (first) homeDial.pick(first.ring, first.time);
    }

    var buttons = data.days.map(function (d, i) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "day";
      button.textContent = d.label;
      button.addEventListener("click", function () { choose(i); });
      $("[data-days]").appendChild(button);
      return button;
    });
    choose(0);
  })();

  /* Doctors list: a thumbnail slice per doctor with the next free day marked on it. */
  $$("[data-mini]").forEach(function (root) {
    var slots = root.dataset.slots.trim();
    new Dial(root, { rings: [{ label: "", minutes: +root.dataset.minutes }], days: [[slots ? slots.split(/\s+/) : []]], bare: true });
  });

  /* Doctor page: the card fills in, and its dial and the time buttons stay in step. */
  (function () {
    var form = $("[data-booking]");
    var root = $("[data-card-dial]");
    if (!form || !root) return;
    var inputs = $$('input[name="start_time"]', form);
    var out = $("[data-card-time]");
    var dial = new Dial(root, {
      rings: [{ label: "", minutes: +root.dataset.minutes }],
      days: [[inputs.map(function (i) { return i.value; })]],
      compact: true,
      onPick: function (ring, time) {
        var input = inputs.find(function (i) { return i.value === time; });
        input.checked = true;
        fill(time);
      },
    });

    function fill(time) {
      out.textContent = time;
      out.classList.remove("is-new");
      void out.offsetWidth;
      out.classList.add("is-new");
      // Logging in or signing up must not lose the picked time.
      $$("[data-carry-time]", form).forEach(function (link) {
        var next = location.pathname + "?date=" + form.date.value + "&time=" + time;
        link.href = link.pathname + "?next=" + encodeURIComponent(next);
      });
    }

    inputs.forEach(function (input) {
      input.addEventListener("change", function () { dial.pick(0, input.value); });
      if (input.checked) dial.pick(0, input.value);
    });
  })();

  /* My visits: the card shows where on the clock the visit sits. */
  $$("[data-visit-dial]").forEach(function (root) {
    new Dial(root, {
      rings: [{ label: "", minutes: +root.dataset.minutes }],
      days: [[[root.dataset.time]]],
      compact: true,
    }).pick(0, root.dataset.time);
  });

  /* Dialogs: close buttons and a click on the backdrop. */
  $$("dialog").forEach(function (dialog) {
    dialog.addEventListener("click", function (event) {
      if (event.target === dialog || event.target.closest("[data-close]")) dialog.close();
    });
  });

  /* The portfolio notice, once per browser session. */
  (function () {
    var notice = $("#portfolio-notice");
    var key = "cedar-notice-seen";
    var seen = false;
    try { seen = sessionStorage.getItem(key) === "1"; } catch (error) { /* storage blocked: just show it */ }
    if (seen || !notice.showModal) return;
    Dial.wood($("[data-rings]", notice));
    notice.addEventListener("close", function () {
      try { sessionStorage.setItem(key, "1"); } catch (error) { /* same */ }
      if (homeDial && !still.matches) homeDial.replay(); // it first played behind the notice
    });
    setTimeout(function () { if (!$("dialog[open]")) notice.showModal(); }, 600);
  })();

  /* Cancelling asks first, then tears the card along its perforation. */
  (function () {
    var dialog = $("#confirm");
    var pending = null;
    if (!dialog.showModal) return; // the form just submits
    document.addEventListener("submit", function (event) {
      var form = event.target;
      if (!form.dataset.confirm || form.dataset.confirmed) return;
      event.preventDefault();
      pending = { form: form, button: event.submitter };
      $("[data-confirm-text]", dialog).textContent = form.dataset.confirm;
      dialog.showModal();
    });
    $("[data-yes]", dialog).addEventListener("click", function () {
      var form = pending.form, button = pending.button;
      var card = form.closest("[data-tear]");
      dialog.close();
      form.dataset.confirmed = "1";
      if (!card || still.matches) return form.requestSubmit(button);
      card.classList.add("is-torn");
      setTimeout(function () { form.requestSubmit(button); }, 650);
    });
  })();

  /* One submit per click, with the button saying what is happening. */
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (event.defaultPrevented) return;
    if (form.dataset.sent) return event.preventDefault();
    form.dataset.sent = "1";
    if (form.dataset.busy && event.submitter) {
      event.submitter.dataset.label = event.submitter.textContent;
      event.submitter.textContent = form.dataset.busy;
      event.submitter.classList.add("is-busy");
    }
  });

  /* Coming back with the browser's back button restores the page as it was left: undo the above. */
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) return;
    $$("form").forEach(function (form) { delete form.dataset.sent; delete form.dataset.confirmed; });
    $$(".is-torn").forEach(function (card) { card.classList.remove("is-torn"); });
    $$(".is-busy").forEach(function (button) {
      button.classList.remove("is-busy");
      button.textContent = button.dataset.label;
    });
  });
})();
