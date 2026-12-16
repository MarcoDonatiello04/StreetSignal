(() => {
  function attach({ input, dropdown, clearBtn, onGetLocation, onSelectPlace }) {
    if (!input || !dropdown) return;

    let debounceTimer = null;
    let activeController = null;
    let activeIndex = -1;
    let currentSuggestions = [];
    let isLoading = false;

    const updateClearVisibility = () => {
      if (clearBtn) {
        clearBtn.hidden = input.value.trim().length === 0;
      }
    };

    const closeDropdown = () => {
      dropdown.hidden = true;
      input.setAttribute("aria-expanded", "false");
      activeIndex = -1;
    };

    const renderDropdown = () => {
      dropdown.innerHTML = "";

      // Prima opzione fissa: Ottieni posizione (sempre presente in cima)
      const locBtn = document.createElement("button");
      locBtn.type = "button";
      locBtn.className = "autocomplete-item autocomplete-item-location";
      locBtn.setAttribute("role", "option");
      locBtn.dataset.index = "0";
      if (activeIndex === 0) locBtn.classList.add("is-highlighted");
      locBtn.innerHTML = `
        <span class="autocomplete-item-icon is-location" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="12" cy="12" r="3"></circle>
            <path d="M12 2v3m0 14v3M2 12h3m14 0h3"></path>
          </svg>
        </span>
        <span class="autocomplete-item-text">
          <span class="autocomplete-item-title">Ottieni posizione</span>
          <span class="autocomplete-item-sub">Usa la tua posizione attuale</span>
        </span>
      `;
      locBtn.addEventListener("mousedown", (e) => {
        e.preventDefault();
        closeDropdown();
        onGetLocation();
      });
      dropdown.appendChild(locBtn);

      if (isLoading) {
        const loadingEl = document.createElement("div");
        loadingEl.className = "autocomplete-status";
        loadingEl.textContent = "Ricerca strade in corso...";
        dropdown.appendChild(loadingEl);
      } else if (currentSuggestions.length > 0) {
        currentSuggestions.forEach((place, idx) => {
          const optionIndex = idx + 1;
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "autocomplete-item";
          btn.setAttribute("role", "option");
          btn.dataset.index = String(optionIndex);
          if (activeIndex === optionIndex) btn.classList.add("is-highlighted");

          const iconSpan = document.createElement("span");
          iconSpan.className = "autocomplete-item-icon";
          iconSpan.setAttribute("aria-hidden", "true");
          iconSpan.innerHTML = `
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 21s-6-5.33-6-10a6 6 0 1 1 12 0c0 4.67-6 10-6 10z"></path>
              <circle cx="12" cy="11" r="2"></circle>
            </svg>
          `;

          const textWrap = document.createElement("span");
          textWrap.className = "autocomplete-item-text";

          const titleEl = document.createElement("span");
          titleEl.className = "autocomplete-item-title";
          titleEl.textContent = place.label;

          textWrap.appendChild(titleEl);
          if (place.sublabel) {
            const subEl = document.createElement("span");
            subEl.className = "autocomplete-item-sub";
            subEl.textContent = place.sublabel;
            textWrap.appendChild(subEl);
          }

          btn.append(iconSpan, textWrap);
          btn.addEventListener("mousedown", (e) => {
            e.preventDefault();
            closeDropdown();
            onSelectPlace(place);
          });
          dropdown.appendChild(btn);
        });
      } else if (input.value.trim().length >= 2) {
        const emptyEl = document.createElement("div");
        emptyEl.className = "autocomplete-status";
        emptyEl.textContent = "Nessuna strada trovata";
        dropdown.appendChild(emptyEl);
      }

      dropdown.hidden = false;
      input.setAttribute("aria-expanded", "true");
    };

    const triggerSearch = () => {
      const query = input.value.trim();
      if (debounceTimer) clearTimeout(debounceTimer);
      if (activeController) {
        activeController.abort();
        activeController = null;
      }

      if (query.length < 2) {
        isLoading = false;
        currentSuggestions = [];
        renderDropdown();
        return;
      }

      isLoading = true;
      renderDropdown();

      debounceTimer = setTimeout(async () => {
        activeController = new AbortController();
        try {
          const searchFn = window.StreetSignalLocation?.searchStreets;
          currentSuggestions = searchFn ? await searchFn(query, activeController.signal) : [];
        } catch (err) {
          if (err?.name === "AbortError") return;
          currentSuggestions = [];
        } finally {
          isLoading = false;
          renderDropdown();
        }
      }, 260);
    };

    input.addEventListener("focus", () => {
      updateClearVisibility();
      renderDropdown();
    });

    input.addEventListener("click", () => {
      if (dropdown.hidden) {
        renderDropdown();
      }
    });

    input.addEventListener("input", () => {
      updateClearVisibility();
      activeIndex = -1;
      triggerSearch();
    });

    input.addEventListener("keydown", (e) => {
      if (dropdown.hidden && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
        renderDropdown();
        return;
      }
      if (dropdown.hidden) return;

      const totalItems = 1 + currentSuggestions.length;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        activeIndex = (activeIndex + 1) % totalItems;
        renderDropdown();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        activeIndex = (activeIndex - 1 + totalItems) % totalItems;
        renderDropdown();
      } else if (e.key === "Enter") {
        if (activeIndex === 0) {
          e.preventDefault();
          closeDropdown();
          onGetLocation();
        } else if (activeIndex > 0 && currentSuggestions[activeIndex - 1]) {
          e.preventDefault();
          const chosen = currentSuggestions[activeIndex - 1];
          closeDropdown();
          onSelectPlace(chosen);
        }
      } else if (e.key === "Escape") {
        closeDropdown();
      }
    });

    if (clearBtn) {
      clearBtn.addEventListener("click", () => {
        input.value = "";
        currentSuggestions = [];
        updateClearVisibility();
        input.focus();
        renderDropdown();
      });
    }

    document.addEventListener("click", (e) => {
      if (!dropdown.contains(e.target) && e.target !== input && e.target !== clearBtn) {
        closeDropdown();
      }
    });

    updateClearVisibility();
  }

  window.StreetSignalAutocomplete = { attach };
})();
