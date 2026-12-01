/* ==========================================================================
   TEMANYO — Interacciones de Landing Page
   ========================================================================== */
(function () {
  "use strict";

  // 1. Año dinámico en footer
  const yearEl = document.getElementById("currentYear");
  if (yearEl) {
    yearEl.textContent = new Date().getFullYear();
  }

  // 2. Sombra sutil del header al hacer scroll
  const siteHeader = document.getElementById("siteHeader");
  if (siteHeader) {
    const onScroll = () => {
      if (window.scrollY > 12) {
        siteHeader.classList.add("is-scrolled");
      } else {
        siteHeader.classList.remove("is-scrolled");
      }
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  // 3. Menú móvil
  const navToggle = document.getElementById("navToggle");
  const mobileMenu = document.getElementById("mobileMenu");
  if (navToggle && mobileMenu) {
    navToggle.addEventListener("click", () => {
      const isOpen = mobileMenu.classList.toggle("is-open");
      navToggle.setAttribute("aria-expanded", String(isOpen));
    });

    mobileMenu.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => {
        mobileMenu.classList.remove("is-open");
        navToggle.setAttribute("aria-expanded", "false");
      });
    });
  }

  // 4. Botón "Solicitar una demo" en sección de cierre enfoca el formulario
  const focusDemoBtn = document.getElementById("focusDemoBtn");
  const nombreInput = document.getElementById("nombre");
  if (focusDemoBtn && nombreInput) {
    focusDemoBtn.addEventListener("click", () => {
      nombreInput.scrollIntoView({ behavior: "smooth", block: "center" });
      setTimeout(() => nombreInput.focus(), 350);
    });
  }

  // 5. Acordeón accesible de Preguntas Frecuentes
  const faqItems = document.querySelectorAll(".faq-item");
  faqItems.forEach((item) => {
    const trigger = item.querySelector(".faq-trigger");
    const panel = item.querySelector(".faq-panel");
    if (!trigger || !panel) return;

    // Ajustar altura inicial del ítem abierto por defecto
    if (item.classList.contains("is-open")) {
      panel.style.maxHeight = panel.scrollHeight + "px";
    }

    trigger.addEventListener("click", () => {
      const currentlyOpen = item.classList.contains("is-open");

      // Cerrar otros ítems para mantener lectura limpia
      faqItems.forEach((other) => {
        if (other !== item && other.classList.contains("is-open")) {
          other.classList.remove("is-open");
          const otherTrigger = other.querySelector(".faq-trigger");
          const otherPanel = other.querySelector(".faq-panel");
          if (otherTrigger) otherTrigger.setAttribute("aria-expanded", "false");
          if (otherPanel) otherPanel.style.maxHeight = null;
        }
      });

      if (currentlyOpen) {
        item.classList.remove("is-open");
        trigger.setAttribute("aria-expanded", "false");
        panel.style.maxHeight = null;
      } else {
        item.classList.add("is-open");
        trigger.setAttribute("aria-expanded", "true");
        panel.style.maxHeight = panel.scrollHeight + "px";
      }
    });
  });

  // 6. Animación sutil al entrar en viewport
  const revealEls = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window && revealEls.length > 0) {
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12, rootMargin: "0px 0px -30px 0px" }
    );
    revealEls.forEach((el) => observer.observe(el));
  } else {
    revealEls.forEach((el) => el.classList.add("is-visible"));
  }

  // 7. Validación y envío real del formulario de contacto / demo
  const contactForm = document.getElementById("contactForm");
  const formAlert = document.getElementById("formAlert");
  const submitBtn = document.getElementById("submitContactBtn");
  const formLoadedAt = Date.now();

  if (contactForm && formAlert && submitBtn) {
    const fields = {
      nombre: document.getElementById("nombre"),
      negocio: document.getElementById("negocio"),
      rubro: document.getElementById("rubro"),
      correo: document.getElementById("correo"),
      telefono: document.getElementById("telefono"),
      mensaje: document.getElementById("mensaje"),
      privacidad: document.getElementById("privacidadCheck"),
      honeypot: document.getElementById("website_url"),
    };

    const setFieldError = (key, hasError) => {
      const el = fields[key];
      const errEl = document.getElementById(`error-${key}`);
      if (el && el.type !== "checkbox") {
        el.classList.toggle("is-invalid", hasError);
      }
      if (errEl) {
        errEl.classList.toggle("visible", hasError);
      }
    };

    const showAlert = (type, message) => {
      formAlert.className = "form-alert";
      formAlert.classList.add(type === "success" ? "form-alert--success" : "form-alert--error");
      formAlert.textContent = message;
    };

    const clearAlert = () => {
      formAlert.className = "form-alert";
      formAlert.textContent = "";
    };

    // Limpiar errores al escribir
    ["nombre", "negocio", "rubro", "correo", "telefono", "privacidad"].forEach((key) => {
      const el = fields[key];
      if (!el) return;
      const evt = el.tagName === "SELECT" || el.type === "checkbox" ? "change" : "input";
      el.addEventListener(evt, () => setFieldError(key, false));
    });

    const validateForm = () => {
      let valid = true;

      const nombreVal = fields.nombre.value.trim();
      const negocioVal = fields.negocio.value.trim();
      const rubroVal = fields.rubro.value.trim();
      const correoVal = fields.correo.value.trim();
      const telefonoVal = fields.telefono.value.trim();

      const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
      const phoneDigits = telefonoVal.replace(/\D/g, "");

      if (nombreVal.length < 2) {
        setFieldError("nombre", true);
        valid = false;
      }
      if (negocioVal.length < 2) {
        setFieldError("negocio", true);
        valid = false;
      }
      if (!rubroVal) {
        setFieldError("rubro", true);
        valid = false;
      }
      if (!emailRegex.test(correoVal)) {
        setFieldError("correo", true);
        valid = false;
      }
      if (phoneDigits.length < 7) {
        setFieldError("telefono", true);
        valid = false;
      }
      if (!fields.privacidad.checked) {
        setFieldError("privacidad", true);
        valid = false;
      }

      return valid;
    };

    contactForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlert();

      if (!validateForm()) {
        showAlert("error", "Por favor revisa los campos resaltados antes de enviar tu solicitud.");
        return;
      }

      const originalBtnText = submitBtn.textContent;
      submitBtn.disabled = true;
      submitBtn.textContent = "Enviando solicitud...";

      const payload = {
        nombre: fields.nombre.value.trim(),
        negocio: fields.negocio.value.trim(),
        rubro: fields.rubro.value.trim(),
        correo: fields.correo.value.trim(),
        telefono: fields.telefono.value.trim(),
        mensaje: fields.mensaje.value.trim(),
        privacidad: fields.privacidad.checked,
        website_url: fields.honeypot ? fields.honeypot.value : "",
        elapsed_ms: Date.now() - formLoadedAt,
      };

      try {
        const res = await fetch("/api/contacto", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });

        const data = await res.json();

        if (res.ok && data.success) {
          showAlert(
            "success",
            data.message || "¡Gracias! Hemos recibido tu solicitud de demo. Nuestro equipo se pondrá en contacto contigo muy pronto."
          );
          contactForm.reset();
        } else {
          showAlert(
            "error",
            data.error || "No pudimos procesar tu solicitud en este momento. Intenta nuevamente."
          );
        }
      } catch (err) {
        console.error("Error enviando solicitud:", err);
        showAlert("error", "Hubo un problema de conexión con el servidor. Por favor intenta de nuevo.");
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = originalBtnText;
      }
    });
  }
})();
