---
id: quote-pipeline
title: Quote pipeline
description: Customers waiting for a quote, customers quoted, and quotes that were made but never moved to Quoted.
kind: workflow
---
1. Count each line: crm_deal_counts with stage Waiting for quote, then with stage Quoted.
   Add sales_manager or responsible_agent when the person asks about someone.
2. Find quotes not moved: crm_deal_counts with quoted_not_moved true and group_by stage.
   These deals have a quote date but are still in a stage before Quoted. Agents sometimes
   quote and forget to move the deal.
3. List them with crm_deal_list, quoted_not_moved true and sort least_recently_updated;
   each has its quoted_at date.
4. Waiting for customer decision comes after Quoted. Count it too when the person asks
   what is still open after quoting.
5. Answer with one line per stage (Waiting for quote, Quoted, quoted but not moved), then
   the not-moved deals with customer, stage, quote date, responsible agent and deal id
   (#12345). Suggest moving each to Quoted; the tools cannot change a stage.
