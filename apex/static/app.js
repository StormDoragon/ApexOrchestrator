const days = [...document.querySelectorAll(".plot-day")];
const selectedCost = document.querySelector("#day-cost");
const selectedCaption = document.querySelector("#day-caption");

function selectDay(day) {
  const previous = document.querySelector('.plot-day[aria-pressed="true"]');
  previous.setAttribute("aria-pressed", "false");
  previous.tabIndex = -1;
  day.setAttribute("aria-pressed", "true");
  day.tabIndex = 0;
  selectedCost.textContent = day.dataset.dayCost;
  selectedCaption.textContent = day.dataset.dayCaption;
}

for (const [index, day] of days.entries()) {
  day.tabIndex = day.getAttribute("aria-pressed") === "true" ? 0 : -1;
  day.addEventListener("click", () => selectDay(day));
  day.addEventListener("keydown", (event) => {
    const position = new Map([
      ["ArrowLeft", Math.max(index - 1, 0)],
      ["ArrowRight", Math.min(index + 1, days.length - 1)],
      ["Home", 0],
      ["End", days.length - 1],
    ]).get(event.key);
    if (position === undefined) return;
    event.preventDefault();
    selectDay(days[position]);
    days[position].focus();
  });
}

for (const button of document.querySelectorAll("[data-copy]")) {
  button.addEventListener("click", async () => {
    const code = document.getElementById(button.dataset.copy);
    try {
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = "Copied";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code);
      window.getSelection().removeAllRanges();
      window.getSelection().addRange(range);
      button.textContent = "Copy selection";
    }
  });
}
