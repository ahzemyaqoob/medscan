// MedScan front-end helpers. Kept in a file because the Content-Security-Policy blocks inline scripts (SC-10).
// Everything checked here is checked again on the server: the browser checks only make the pages
// friendlier, they are not a security measure (SC-08).
document.addEventListener("DOMContentLoaded", function () {

  // ---- Mark a field as wrong (or right again): red border, message below it (D79)
  function markField(inputs, box, feedbackId, message) {
    inputs.forEach(function (input) { input.classList.toggle("is-invalid", !!message); });
    if (box) { box.classList.toggle("has-error", !!message); }
    var feedback = document.getElementById(feedbackId);
    if (feedback) {
      feedback.classList.toggle("d-block", !!message);
      if (message) { feedback.textContent = message; }
    }
  }

  // ---- Checks that run BEFORE the confirmation dialog, so the dialog only asks about a complete form.
  // The server checks the same rules again (SC-08); these only save a round trip.
  var checks = {
    review: function (form) {                                  // P12: diagnosis chosen (D39), notes for "Other" (D44)
      var radios = Array.prototype.slice.call(form.querySelectorAll("input[name='final_class']"));
      var chosen = form.querySelector("input[name='final_class']:checked");
      var notes = form.querySelector("textarea[name='notes']");
      var noChoice = !chosen;
      var noNotes = !noChoice && chosen.value === "Other" && !notes.value.trim();
      markField(radios, form.querySelector(".choice-grid"), "final-feedback",
                noChoice ? "Please select the final diagnosis." : null);
      markField([notes], null, "notes-feedback", noNotes ? "Please describe the finding in the notes." : null);
      if (noChoice) { radios[0].focus(); return false; }
      if (noNotes) { notes.focus(); return false; }
      return true;
    }
  };
  var reviewForm = document.querySelector("form[data-check='review']");
  if (reviewForm) {                                            // a corrected field loses its red mark at once
    reviewForm.addEventListener("change", function (event) {
      if (event.target.name === "final_class") {
        markField(Array.prototype.slice.call(reviewForm.querySelectorAll("input[name='final_class']")),
                  reviewForm.querySelector(".choice-grid"), "final-feedback", null);
        if (event.target.value !== "Other") { markField([reviewForm.querySelector("textarea[name='notes']")], null, "notes-feedback", null); }
      }
    });
    reviewForm.querySelector("textarea[name='notes']").addEventListener("input", function (event) {
      if (event.target.value.trim()) { markField([event.target], null, "notes-feedback", null); }
    });
  }

  // ---- Confirmation before irreversible actions (NFR-11, D99), in MedScan's own dialog (base.html):
  // <form data-confirm="Question" data-confirm-title="…" data-confirm-ok="Button text" data-confirm-back="…"
  //       data-confirm-danger data-confirm-choice="radio group shown in the dialog" data-confirm-choice-label="…"
  //       data-check="review">  (the dialog in base.html holds no words of its own: admin pages show no medical terms, D21)
  var dialogEl = document.getElementById("confirm-dialog");
  var dialog = (dialogEl && window.bootstrap) ? window.bootstrap.Modal.getOrCreateInstance(dialogEl) : null;
  var pending = null;
  var opener = null;                                           // what had the focus before the dialog opened

  function chosenLabel(form) {
    var name = form.dataset.confirmChoice;
    var checked = name ? form.querySelector("input[name='" + name + "']:checked") : null;
    if (!checked) { return ""; }
    var label = form.querySelector("label[for='" + checked.id + "']");
    return label ? label.textContent.trim() : checked.value;
  }

  function askToConfirm(form) {                                // true = go ahead now; false = wait for the dialog
    var choice = chosenLabel(form);
    if (!dialog) {                                             // Bootstrap could not be loaded: the browser's own box
      return window.confirm(form.dataset.confirm + (choice ? "\n\n" + (form.dataset.confirmChoiceLabel || "") + ": " + choice : ""));
    }
    document.getElementById("confirm-title").textContent = form.dataset.confirmTitle || "Please confirm";
    document.getElementById("confirm-text").textContent = form.dataset.confirm;
    document.getElementById("confirm-choice").classList.toggle("d-none", !choice);
    document.getElementById("confirm-choice-label").textContent = form.dataset.confirmChoiceLabel || "";
    document.getElementById("confirm-choice-value").textContent = choice;
    var ok = document.getElementById("confirm-ok");
    ok.textContent = form.dataset.confirmOk || "Confirm";
    ok.className = "btn " + ("confirmDanger" in form.dataset ? "btn-danger" : "btn-primary");
    document.getElementById("confirm-back").textContent = form.dataset.confirmBack || "Go back";
    pending = form;
    opener = document.activeElement;
    dialog.show();
    return false;
  }

  if (dialog) {
    document.getElementById("confirm-ok").addEventListener("click", function () {
      var form = pending;
      pending = null;
      dialog.hide();
      if (form) {
        form.dataset.confirmed = "1";
        if (form.requestSubmit) { form.requestSubmit(); } else { form.submit(); }
      }
    });
    // the safe choice has the focus first, so pressing Enter by habit does not confirm an irreversible action
    dialogEl.addEventListener("shown.bs.modal", function () { document.getElementById("confirm-back").focus(); });
    // closing without confirming (Go back, Escape) gives the focus back to where it was (WCAG 2.4.3, D115)
    dialogEl.addEventListener("hidden.bs.modal", function () {
      if (opener && document.contains(opener) && typeof opener.focus === "function") { opener.focus(); }
      opener = null;
    });
  }

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (form.dataset.confirmed === "1") { delete form.dataset.confirmed; return; }   // confirmed in the dialog
      var check = checks[form.dataset.check];
      if ((check && !check(form)) || !askToConfirm(form)) {
        event.preventDefault();
        event.stopImmediatePropagation();                      // e.g. no "Submitting…" while the dialog is open
      }
    });
  });

  // ---- Delete-my-account dialog (P05, D118): the password is asked inside the dialog. An empty password is
  // reported in the dialog without sending anything; a wrong one comes back from the server with the dialog
  // open again (data-show-on-load). The server checks everything again (SC-08).
  var deleteDialog = document.getElementById("delete-dialog");
  if (deleteDialog) {
    var deleteForm = deleteDialog.querySelector("form[data-delete-form]");
    var passwordInput = deleteForm.querySelector("input[name='del-password']");
    var passwordGroup = passwordInput.closest(".input-group");
    var describePassword = function (message) {
      var feedback = passwordGroup.querySelector(".invalid-feedback");
      if (message && !feedback) {
        feedback = document.createElement("div");
        feedback.className = "invalid-feedback";
        passwordGroup.appendChild(feedback);
      }
      if (feedback) {
        feedback.id = "delete-password-feedback";
        if (message) { feedback.textContent = message; }
      }
      passwordInput.classList.toggle("is-invalid", !!message);
      if (message) {
        passwordInput.setAttribute("aria-invalid", "true");
        passwordInput.setAttribute("aria-describedby", "delete-password-feedback");
      } else {
        passwordInput.removeAttribute("aria-invalid");
        passwordInput.removeAttribute("aria-describedby");
      }
    };
    if (passwordInput.classList.contains("is-invalid")) {      // the server sent the error: connect it to the field
      var sent = passwordGroup.querySelector(".invalid-feedback");
      describePassword(sent ? sent.textContent : null);
    }
    deleteForm.addEventListener("submit", function (event) {
      if (!passwordInput.value) {
        describePassword("Please enter your password to confirm.");
        passwordInput.focus();
        event.preventDefault();
        event.stopImmediatePropagation();                      // no "Submitting…" for a form that was not sent
      }
    });
    passwordInput.addEventListener("input", function () { if (passwordInput.value) { describePassword(null); } });
    // the typing cursor is in the password field as soon as the dialog is open
    deleteDialog.addEventListener("shown.bs.modal", function () { passwordInput.focus(); });
    deleteDialog.addEventListener("hidden.bs.modal", function () { passwordInput.value = ""; describePassword(null); });
    if (deleteDialog.hasAttribute("data-show-on-load") && window.bootstrap) {
      window.bootstrap.Modal.getOrCreateInstance(deleteDialog).show();
    }
  }

  // ---- Login paused (P02, D119): the banner counts the time down and, when it is over, removes itself and
  // switches the form on again. The server refuses attempts during the pause in any case (SC-03).
  var lockBanner = document.getElementById("lock-banner");
  if (lockBanner) {
    var lockTimer = lockBanner.querySelector("[data-lock-timer]");
    var lockEnds = Date.now() + parseInt(lockBanner.dataset.lockSeconds, 10) * 1000;
    var lockFields = document.querySelector("fieldset[data-login-fields]");
    var twoDigits = function (n) { return (n < 10 ? "0" : "") + n; };
    var lockTick = window.setInterval(function () {
      var left = Math.max(0, Math.ceil((lockEnds - Date.now()) / 1000));
      lockTimer.textContent = twoDigits(Math.floor(left / 60)) + ":" + twoDigits(left % 60);
      if (left > 0) { return; }
      window.clearInterval(lockTick);
      lockBanner.hidden = true;
      document.getElementById("lock-ended").hidden = false;
      lockFields.disabled = false;
      var password = lockFields.querySelector("input[type=password]");
      if (password) { password.value = ""; password.focus(); }
    }, 1000);
  }

  // ---- Grad-CAM heat-map over the X-ray (P12, US-17, D100/D101). Off at first, so the doctor looks at the
  // X-ray itself before seeing the AI's explanation. The overlay is laid exactly over the picture (the
  // picture is scaled to fit the frame, so its position is read from the page) with the chosen opacity.
  var heatmapControls = document.querySelector("[data-heatmap-controls]");
  if (heatmapControls) {
    var xrayImage = document.getElementById("xray-image");
    var layer = document.getElementById("heatmap-layer");
    var toggle = document.getElementById("heatmap-toggle");
    var slider = document.getElementById("heatmap-opacity");
    var sliderValue = document.getElementById("heatmap-opacity-value");

    var placeLayer = function () {
      layer.style.left = xrayImage.offsetLeft + "px";
      layer.style.top = xrayImage.offsetTop + "px";
      layer.style.width = xrayImage.offsetWidth + "px";
      layer.style.height = xrayImage.offsetHeight + "px";
    };
    var updateHeatmap = function () {
      var on = toggle.checked;
      layer.hidden = !on;
      slider.disabled = !on;
      layer.style.opacity = String(slider.value / 100);
      sliderValue.textContent = slider.value + " %";
      if (on) { placeLayer(); }
    };
    toggle.addEventListener("change", updateHeatmap);
    slider.addEventListener("input", updateHeatmap);
    xrayImage.addEventListener("load", placeLayer);
    window.addEventListener("resize", placeLayer);
    if (window.ResizeObserver) { new ResizeObserver(placeLayer).observe(xrayImage); }
    updateHeatmap();                                           // the browser may restore the switch when going back
  }

  // ---- Show / hide password (button next to every password field)
  document.querySelectorAll("button[data-toggle-password]").forEach(function (button) {
    var input = document.getElementById(button.dataset.togglePassword);
    button.addEventListener("click", function () {
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      button.textContent = show ? "Hide" : "Show";
      button.setAttribute("aria-pressed", show ? "true" : "false");
    });
  });

  // ---- Prevent double submission: disable the button after the first click
  function busy(form) {
    var button = form.querySelector("[type=submit]");
    if (button) {
      button.disabled = true;
      if (button.dataset.busyText) { button.textContent = button.dataset.busyText; }
    }
  }
  document.querySelectorAll("form[data-submit-once]").forEach(function (form) {
    form.addEventListener("submit", function () { busy(form); });
  });

  // ---- Upload form (P08): preview, file information and checks BEFORE sending (D83)
  var uploadForm = document.querySelector("form[data-upload-form]");
  if (uploadForm) {
    var fileInput = uploadForm.querySelector("input[type=file]");
    var consent = uploadForm.querySelector("input[type=checkbox]");
    var maxBytes = parseInt(uploadForm.dataset.maxBytes, 10);
    var img = document.getElementById("preview");
    var empty = document.getElementById("preview-empty");
    var info = document.getElementById("preview-info");

    var dropzone = uploadForm.querySelector("[data-dropzone]");

    // mark the field, its surrounding box and the message below it (the message is outside the box)
    function setError(input, feedbackId, message) {
      var feedback = document.getElementById(feedbackId);
      input.classList.toggle("is-invalid", !!message);
      feedback.classList.toggle("d-block", !!message);
      var box = input.closest("[data-dropzone]") || input.closest(".consent");
      if (box) { box.classList.toggle(box.matches("[data-dropzone]") ? "is-invalid" : "has-error", !!message); }
      if (message) { feedback.textContent = message; }
    }

    // dropping a file on the box works natively (the file input covers it); this only highlights the box
    if (dropzone) {
      ["dragenter", "dragover"].forEach(function (type) {
        fileInput.addEventListener(type, function () { dropzone.classList.add("is-dragover"); });
      });
      ["dragleave", "drop"].forEach(function (type) {
        fileInput.addEventListener(type, function () { dropzone.classList.remove("is-dragover"); });
      });
    }

    function fileProblem(file) {
      if (!file) { return "Please choose an image file."; }
      if (!/^image\/(png|jpeg)$/.test(file.type)) { return "Only PNG and JPEG images are accepted."; }
      if (file.size > maxBytes) { return "The file is larger than " + Math.round(maxBytes / 1048576) + " MB."; }
      return null;
    }

    fileInput.addEventListener("change", function () {
      var file = fileInput.files[0];
      var problem = file ? fileProblem(file) : null;
      setError(fileInput, "xray-feedback", problem);
      info.textContent = file ? "Selected: " + file.name + " (" + (file.size / 1048576).toFixed(1) + " MB)" : "";
      if (file && !problem) {
        img.src = URL.createObjectURL(file);
        img.classList.remove("d-none");
        empty.classList.add("d-none");
      } else {
        img.classList.add("d-none");
        empty.classList.remove("d-none");
      }
    });

    consent.addEventListener("change", function () {
      if (consent.checked) { setError(consent, "consent-feedback", null); }
    });

    uploadForm.addEventListener("submit", function (event) {
      var problem = fileProblem(fileInput.files[0]);
      var noConsent = !consent.checked;
      setError(fileInput, "xray-feedback", problem);
      setError(consent, "consent-feedback", noConsent ? "Please tick the box to confirm your consent." : null);
      if (problem || noConsent) {
        event.preventDefault();                       // nothing is sent, so the chosen file stays selected
        (problem ? fileInput : consent).focus();
        return;
      }
      busy(uploadForm);
    });
  }

  // ---- Statistics charts (P16, US-26). Chart.js draws numbers that are also in a table on the page; if the
  // library could not be loaded (offline, blocked), the tables are simply opened instead of the charts.
  var chartCanvases = document.querySelectorAll("canvas[data-chart]");
  if (chartCanvases.length) {
    if (typeof Chart === "undefined") {
      document.querySelectorAll("details[data-chart-table]").forEach(function (d) { d.open = true; });
      chartCanvases.forEach(function (c) { c.closest(".chart").classList.add("d-none"); });
    } else {
      var css = getComputedStyle(document.documentElement);
      var token = function (name) { return css.getPropertyValue(name).trim(); };
      var ink = token("--ms-ink"), muted = token("--ms-ink-muted"), grid = token("--ms-chart-grid");
      Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
      Chart.defaults.font.size = 14;
      Chart.defaults.color = muted;                       // axis text wears a text colour, never the data colour
      Chart.defaults.animation = false;                   // calm, and no motion for people who asked for none
      chartCanvases.forEach(function (canvas) {
        var spec = JSON.parse(canvas.getAttribute("data-chart"));
        var column = spec.kind === "column";
        var colours = spec.palette ? spec.palette.map(function (k) { return token("--ms-chart-" + k); }) : token("--ms-chart-bar");
        var count = { beginAtZero: true, grid: { color: grid }, border: { display: false }, ticks: { precision: 0, color: muted } };
        var names = { grid: { display: false }, ticks: { color: column ? muted : ink, maxRotation: 0, autoSkip: true, autoSkipPadding: 12 } };
        new Chart(canvas, {
          type: "bar",
          data: { labels: spec.labels, datasets: [{ label: "Cases", data: spec.values, backgroundColor: colours,
                  maxBarThickness: 24, borderRadius: column ? { topLeft: 4, topRight: 4 } : { topRight: 4, bottomRight: 4 },
                  borderSkipped: column ? "bottom" : "left" }] },
          options: { indexAxis: column ? "x" : "y", responsive: true, maintainAspectRatio: false,
                     scales: column ? { x: names, y: count } : { x: count, y: names },
                     plugins: { legend: { display: false },
                                tooltip: { callbacks: { label: function (c) { return c.parsed[column ? "y" : "x"] + " " + (c.parsed[column ? "y" : "x"] === 1 ? "case" : "cases"); } } } } }
        });
      });
    }
  }
});
