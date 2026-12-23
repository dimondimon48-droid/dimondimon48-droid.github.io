/**
 * Google Apps Script Blueprint: Daily KPI Aggregation & Telegram Digest Alert
 * Setup: store TG_BOT_TOKEN and TG_CHAT_ID in Project Settings -> Script Properties.
 */

function sendDailyKpiDigest() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var sheet = ss.getSheetByName("Orders") || ss.getActiveSheet();
  var values = sheet.getDataRange().getValues();
  if (values.length < 2) return;

  var header = values[0];
  var revenueCol = header.indexOf("Revenue");
  var costCol = header.indexOf("Cost");
  var statusCol = header.indexOf("Status");

  var totalRevenue = 0;
  var totalCost = 0;
  var closedDeals = 0;

  for (var i = 1; i < values.length; i++) {
    var row = values[i];
    var status = statusCol >= 0 ? String(row[statusCol]).toLowerCase() : "";
    if (status === "paid" || status === "closed") {
      totalRevenue += Number(row[revenueCol] || 0);
      totalCost += Number(row[costCol] || 0);
      closedDeals++;
    }
  }

  var profit = totalRevenue - totalCost;
  var marginPct = totalRevenue > 0 ? ((profit / totalRevenue) * 100).toFixed(1) : "0.0";

  var props = PropertiesService.getScriptProperties();
  var token = props.getProperty("TG_BOT_TOKEN");
  var chatId = props.getProperty("TG_CHAT_ID");
  if (!token || !chatId) {
    Logger.log("Missing TG_BOT_TOKEN or TG_CHAT_ID in Script Properties.");
    return;
  }

  var text = [
    "Daily KPI Digest",
    "Closed deals: " + closedDeals,
    "Revenue: $" + totalRevenue.toFixed(2),
    "Profit: $" + profit.toFixed(2) + " (" + marginPct + "% margin)",
  ].join("\n");

  UrlFetchApp.fetch("https://api.telegram.org/bot" + token + "/sendMessage", {
    method: "post",
    payload: {
      chat_id: chatId,
      text: text,
      disable_web_page_preview: "true",
    },
    muteHttpExceptions: true,
  });
}

function installDailyTrigger() {
  ScriptApp.newTrigger("sendDailyKpiDigest")
    .timeBased()
    .everyDays(1)
    .atHour(9)
    .create();
}
