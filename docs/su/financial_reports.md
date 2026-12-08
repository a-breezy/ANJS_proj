# Financial reports (super-users)

## Who can see them
Only super-users see the Financials tab. It is the fourth tab on a super-user's bottom bar (Home, Search, Ask, Financials, Add book, Account). Nothing in this document contains real figures: all numbers come from the live report in the app, so ask the app, not this page, for amounts.

## What revenue means
Revenue always means what customers actually paid, with sales tax included. Total sales in the Ask assistant's report is after discounts and before tax. Revenue is not profit.

## Overview figures
The Overview view shows tiles for total revenue, this month so far, last month with the percent change, number of orders, average order value, tax collected, discounts given, and the guest against member share of revenue. Under the tiles come the top books and top categories by revenue.

## The monthly chart
A bar chart shows revenue for the last 12 months, empty months included. Each bar is labelled with its percent change on the month before. The current month is drawn lighter and marked with an asterisk because it is not finished, so compare it with care. Hover a bar for the exact figure.

## Orders view
The Orders view lists every order, members and guests, newest first, with order number, date, customer, items, total and status. Guest orders are included and shown as Guest with their email. Chips above the table filter by status and show how many orders each status has.

## Order status flow
Orders move one step at a time: processing, ready to ship, shipped, delivered. Select one or more rows and press Advance selected. A delivered order stays delivered. Older orders with an unknown status count as processing. Customers see the change in their Orders tab and Home tracker.

## AI insights view
The AI insights view shows suggestions worked out from the data, so it works with Ollama off. They cover best and slowest month, this month's pace, average order value, categories trending up or down, VIP share, guest conversion, orders waiting to ship and reorder candidates. The Generate AI insights button asks the local model for more ideas. It sends only the aggregated report, never customer names or emails, and it also receives the revenue playbook.

## Export to CSV
Press Export CSV at the top right and pick a folder. Two files are written. orders.csv has one row per order with order number, date, month, customer type, customer, status, item count, book titles, subtotal, discount, tax, total and billing ZIP. monthly_summary.csv has month, orders, revenue, change and percent change for every month from the first order to now.

## Excel-safe files
Both files are UTF-8 with a byte-order mark so Excel reads them correctly. Money columns are plain numbers with no dollar sign. Any text cell starting with an equals sign, plus, minus, at sign, tab or carriage return gets a leading apostrophe so Excel cannot run it as a formula.

## Demo data
To make the reports look lived-in, run scripts/seed_demo_data.py. It adds about 35 demo customers and about 460 orders over the last 12 months, a quarter of them guest orders, plus some reviews. Run it with the remove option to delete exactly the demo data, or with the store option to use a throwaway store.
