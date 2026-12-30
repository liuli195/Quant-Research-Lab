// Adapted from Quant-Trading 0d1becd, jq_automation/snippets/compile.js.
// Read only the execution panels: source code may itself contain ERROR.
() => {
    const visible = el => el.getClientRects().length > 0;
    const running = Array.from(document.querySelectorAll(
        "#cancel-daily-backtest-button,.cancel-build,.cancel-button"
    )).some(visible);
    const errors = document.getElementById("daily-errors-tab");
    const log = document.querySelector("#daily-logs-tab,#daily-log-tab");
    return {running, errors: errors?.innerText.trim() ?? null,
            log: log?.innerText.trim() ?? null};
}
