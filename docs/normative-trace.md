# Трассировка расчётных выходов

Числитель учитывает классифицированные строки, включая ввод и допущения. Знаменатель ограничен найденными зависимостями выходов. Это не доля принятых норм. Полные цепочки и строки доступны в trace.jsonl.

Модуль | Разобрано / найдено | Первые пробелы | Docstring | Вне трассы, требуют разбора
---|---:|---|---:|---:
.gitleaks.toml | 0/0 |  | 0 | 2
agent_access.py | 0/0 |  | 3 | 31
auction_search/__init__.py | 0/0 |  | 0 | 1
auction_search/access_keys.py | 0/0 |  | 0 | 130
auction_search/adapters/base.py | 0/0 |  | 0 | 4
auction_search/adapters/browser_probe.py | 0/0 |  | 0 | 56
auction_search/adapters/efrsb.py | 0/0 |  | 0 | 253
auction_search/adapters/etp_gpb.py | 0/0 |  | 0 | 128
auction_search/adapters/etp_probe.py | 0/0 |  | 0 | 73
auction_search/adapters/etp_rf.py | 0/0 |  | 0 | 80
auction_search/adapters/fedresurs.py | 0/0 |  | 0 | 140
auction_search/adapters/investmoscow.py | 0/0 |  | 0 | 68
auction_search/adapters/lot_online.py | 0/0 |  | 0 | 156
auction_search/adapters/nistp.py | 0/0 |  | 0 | 60
auction_search/adapters/roseltorg.py | 0/0 |  | 0 | 292
auction_search/adapters/roseltorg_probe.py | 0/0 |  | 0 | 97
auction_search/adapters/roseltorg_public.py | 0/0 |  | 0 | 7
auction_search/adapters/sberbank_ast.py | 0/0 |  | 0 | 114
auction_search/adapters/source_page.py | 0/0 |  | 0 | 21
auction_search/adapters/torgi_gov.py | 0/0 |  | 0 | 345
auction_search/api.py | 0/0 |  | 0 | 1936
auction_search/archives.py | 0/0 |  | 0 | 45
auction_search/bridge.py | 0/0 |  | 0 | 56
auction_search/catalogue_quality.py | 0/0 |  | 0 | 28
auction_search/classifier.py | 0/0 |  | 0 | 48
auction_search/cli.py | 0/0 |  | 0 | 11
auction_search/deadline.py | 0/0 |  | 0 | 14
auction_search/developaid_mapper.py | 0/0 |  | 0 | 20
auction_search/documents.py | 0/0 |  | 0 | 78
auction_search/egrn_archive.py | 0/0 |  | 0 | 40
auction_search/egrn_extracts.py | 0/0 |  | 0 | 134
auction_search/egrn_print_form.py | 0/0 |  | 0 | 123
auction_search/egrn_store.py | 0/0 |  | 0 | 82
auction_search/equity_assets.py | 0/0 |  | 0 | 55
auction_search/equity_stake.py | 0/0 |  | 0 | 79
auction_search/export_areas.py | 0/0 |  | 0 | 26
auction_search/export_columns.py | 0/0 |  | 0 | 54
auction_search/history_cli.py | 0/0 |  | 0 | 14
auction_search/krt.py | 0/0 |  | 0 | 42
auction_search/krt_api_probe.py | 0/0 |  | 0 | 38
auction_search/krt_contour_objects.py | 0/0 |  | 0 | 246
auction_search/krt_early_projects.py | 0/0 |  | 0 | 32
auction_search/krt_investment_card.py | 0/0 |  | 0 | 317
auction_search/krt_investment_score.py | 0/0 |  | 0 | 390
auction_search/krt_manual_contour.py | 0/0 |  | 0 | 182
auction_search/krt_notice.py | 0/0 |  | 0 | 81
auction_search/krt_photo_outline.py | 0/0 |  | 0 | 164
auction_search/krt_pipeline.py | 0/0 |  | 0 | 174
auction_search/krt_project_site.py | 0/0 |  | 0 | 108
auction_search/krt_ranking.py | 0/0 |  | 0 | 429
auction_search/krt_reconciliation.py | 0/0 |  | 0 | 25
auction_search/krt_screening.py | 0/0 |  | 0 | 481
auction_search/krt_tenders.py | 0/0 |  | 0 | 76
auction_search/krt_territory.py | 0/0 |  | 0 | 96
auction_search/krt_watch.py | 0/0 |  | 0 | 57
auction_search/land_map.py | 0/0 |  | 0 | 43
auction_search/lot_documents.py | 0/0 |  | 0 | 74
auction_search/lot_notes.py | 0/0 |  | 0 | 226
auction_search/models.py | 0/0 |  | 0 | 16
auction_search/nagatino_export.py | 0/0 |  | 0 | 193
auction_search/nagatino_parcels.py | 0/0 |  | 0 | 572
auction_search/nagatino_ui.py | 0/0 |  | 0 | 632
auction_search/parsing.py | 0/0 |  | 0 | 61
auction_search/preset_mapper.py | 0/0 |  | 0 | 49
auction_search/privatization.py | 0/0 |  | 0 | 110
auction_search/profile_fit.py | 0/0 |  | 0 | 72
auction_search/reading.py | 0/0 |  | 0 | 39
auction_search/service.py | 0/0 |  | 0 | 106
auction_search/ui.py | 0/0 |  | 0 | 1889
auction_search/view_access.py | 0/0 |  | 0 | 85
browser_launch.py | 0/19 | 32, 33, 34, 35, 41, 43, 44, 45 | 2 | 9
build_curve.py | 0/10 | 28, 29, 30, 31, 32, 37, 39, 40 | 7 | 14
contracts_body_ocr_model.py | 0/0 |  | 1 | 12
data/mo_market_price.csv | 0/0 |  | 0 | 57
data/mo_vri_kd.csv | 0/0 |  | 0 | 56
data/moscow_parking_k2.csv | 0/0 |  | 0 | 132
data/normatives/registry.json | 0/0 |  | 0 | 2549
data/upks_oks_quarters.csv.gz | 0/0 |  | 0 | 1
desktop/windows/app.py | 0/0 |  | 0 | 26
desktop/windows/smoke_profile.py | 0/0 |  | 0 | 11
desktop/windows/smoke_test.py | 0/0 |  | 0 | 23
developaid_actuals.py | 0/170 | 754, 755, 756, 757, 758, 759, 760, 761 | 43 | 740
developaid_admin_expenses.py | 0/0 |  | 1 | 83
developaid_admin_expenses_cash.py | 0/0 |  | 4 | 176
developaid_admin_expenses_classification_audit.py | 0/0 |  | 1 | 86
developaid_admin_expenses_source.py | 0/0 |  | 5 | 159
developaid_admin_expenses_unit_observability.py | 0/0 |  | 2 | 66
developaid_budget_funding_layout_proof.py | 0/0 |  | 2 | 105
developaid_budget_funding_source.py | 0/0 |  | 15 | 438
developaid_cached_source_audit.py | 0/0 |  | 7 | 267
developaid_contract_act_dates.py | 0/0 |  | 12 | 82
developaid_contract_act_xlsx.py | 0/0 |  | 0 | 49
developaid_contract_acts.py | 0/0 |  | 9 | 84
developaid_contract_builder_plan.py | 0/0 |  | 1 | 55
developaid_contract_comparison.py | 0/0 |  | 3 | 103
developaid_contract_comparison_export.py | 0/0 |  | 2 | 346
developaid_contract_control.py | 0/0 |  | 10 | 281
developaid_contract_correction.py | 0/0 |  | 2 | 169
developaid_contract_detail_history.py | 0/0 |  | 8 | 243
developaid_contract_disk_auto.py | 0/0 |  | 0 | 45
developaid_contract_disk_source.py | 0/0 |  | 6 | 419
developaid_contract_disk_weekly.py | 0/0 |  | 1 | 231
developaid_contract_document_delivery.py | 0/0 |  | 1 | 77
developaid_contract_documents.py | 0/0 |  | 28 | 1134
developaid_contract_duplicate_proof.py | 0/0 |  | 1 | 56
developaid_contract_estimate_composition.py | 0/0 |  | 3 | 70
developaid_contract_estimate_discovery.py | 0/0 |  | 3 | 197
developaid_contract_execution_books.py | 0/0 |  | 4 | 145
developaid_contract_fact.py | 0/0 |  | 19 | 634
developaid_contract_files.py | 0/0 |  | 10 | 585
developaid_contract_gpr.py | 0/0 |  | 13 | 407
developaid_contract_gpr_export.py | 0/0 |  | 4 | 585
developaid_contract_gpr_reporting.py | 0/0 |  | 6 | 144
developaid_contract_hierarchy.py | 0/0 |  | 0 | 10
developaid_contract_identity.py | 0/0 |  | 6 | 222
developaid_contract_identity_store.py | 0/0 |  | 6 | 188
developaid_contract_link_choices.py | 0/0 |  | 2 | 51
developaid_contract_match_cache.py | 0/0 |  | 5 | 27
developaid_contract_match_verify.py | 0/0 |  | 1 | 42
developaid_contract_metadata_budget.py | 0/0 |  | 0 | 45
developaid_contract_ownership.py | 0/0 |  | 1 | 183
developaid_contract_parse_refresh.py | 0/0 |  | 4 | 103
developaid_contract_pdf_intake.py | 0/0 |  | 2 | 133
developaid_contract_pending_export.py | 0/0 |  | 0 | 113
developaid_contract_period_stream.py | 0/0 |  | 6 | 124
developaid_contract_physical_audit.py | 0/0 |  | 1 | 132
developaid_contract_physical_sheets.py | 0/0 |  | 0 | 62
developaid_contract_plan.py | 0/0 |  | 2 | 145
developaid_contract_prepared_index.py | 0/0 |  | 8 | 139
developaid_contract_price.py | 0/0 |  | 3 | 67
developaid_contract_price_provenance.py | 0/0 |  | 2 | 64
developaid_contract_rds.py | 0/0 |  | 4 | 1035
developaid_contract_register_display.py | 0/0 |  | 7 | 275
developaid_contract_register_response.py | 0/0 |  | 1 | 13
developaid_contract_relative_start.py | 0/0 |  | 4 | 99
developaid_contract_scan.py | 0/0 |  | 6 | 206
developaid_contract_scan_body_cache.py | 0/0 |  | 5 | 238
developaid_contract_scan_continuation.py | 0/0 |  | 7 | 127
developaid_contract_scan_evidence_catalogue.py | 0/0 |  | 5 | 186
developaid_contract_scan_geometry.py | 0/0 |  | 34 | 320
developaid_contract_scan_geometry_preview.py | 0/0 |  | 4 | 74
developaid_contract_scan_quote_export.py | 0/0 |  | 3 | 49
developaid_contract_scan_quotes.py | 0/0 |  | 3 | 164
developaid_contract_scan_rds_candidates.py | 0/0 |  | 9 | 116
developaid_contract_scan_rds_review.py | 0/0 |  | 3 | 47
developaid_contract_scan_table_candidate.py | 0/0 |  | 11 | 248
developaid_contract_scan_table_observations.py | 0/0 |  | 10 | 366
developaid_contract_scan_table_review.py | 0/0 |  | 3 | 78
developaid_contract_scan_table_roles.py | 0/0 |  | 5 | 261
developaid_contract_schedule_links.py | 0/0 |  | 8 | 340
developaid_contract_source_review.py | 0/0 |  | 9 | 307
developaid_contract_spreadsheet_acts.py | 0/0 |  | 2 | 95
developaid_contract_stage_profile.py | 0/0 |  | 2 | 39
developaid_contract_statement_components.py | 0/0 |  | 2 | 178
developaid_contract_statement_proof.py | 0/0 |  | 3 | 36
developaid_contract_term_admission.py | 0/0 |  | 0 | 80
developaid_contract_terms.py | 0/0 |  | 2 | 85
developaid_contract_weekly_scan_audit.py | 0/0 |  | 2 | 131
developaid_contract_wire.py | 0/0 |  | 5 | 115
developaid_contract_withdrawal.py | 0/0 |  | 1 | 137
developaid_contract_workforce.py | 0/0 |  | 7 | 269
developaid_cost_aggregation.py | 0/0 |  | 3 | 172
developaid_cost_structure.py | 0/0 |  | 0 | 87
developaid_credit_repayment.py | 0/0 |  | 35 | 936
developaid_credit_sources.py | 0/0 |  | 13 | 169
developaid_cumulative_progress.py | 0/0 |  | 10 | 212
developaid_demo_project_view.py | 0/0 |  | 2 | 132
developaid_disk_metadata_transport.py | 0/0 |  | 2 | 71
developaid_finance_allocations.py | 0/0 |  | 2 | 65
developaid_finance_management.py | 0/0 |  | 1 | 66
developaid_finance_math.py | 0/0 |  | 7 | 115
developaid_finance_money_bridge.py | 0/0 |  | 2 | 107
developaid_finance_units.py | 0/0 |  | 1 | 21
developaid_funding_reconciliation.py | 0/0 |  | 6 | 365
developaid_funding_schedule.py | 0/0 |  | 16 | 185
developaid_gpr_brief.py | 0/0 |  | 2 | 93
developaid_gpr_corpus.py | 0/0 |  | 8 | 156
developaid_gpr_cumulative_matching.py | 0/0 |  | 5 | 256
developaid_gpr_packages.py | 0/0 |  | 12 | 70
developaid_gpr_preview_page.py | 0/0 |  | 2 | 158
developaid_gpr_source_prepare.py | 0/0 |  | 2 | 88
developaid_gpr_source_state.py | 0/0 |  | 1 | 35
developaid_gpr_summary.py | 0/0 |  | 3 | 99
developaid_gpr_work_forecast.py | 0/0 |  | 8 | 229
developaid_hotel_strategy.py | 0/0 |  | 26 | 427
developaid_krt_origin_audit.py | 0/0 |  | 1 | 125
developaid_krt_weekly_trace.py | 0/0 |  | 1 | 136
developaid_land_cadastral.py | 0/68 | 16, 20, 26, 28, 29, 30, 35, 46 | 2 | 10
developaid_land_rent.py | 3/446 | 24, 26, 27, 28, 29, 32, 34, 35 | 16 | 43
developaid_legal_cases.py | 0/0 |  | 5 | 257
developaid_management_report.py | 0/0 |  | 82 | 2753
developaid_management_report_jobs.py | 0/0 |  | 5 | 186
developaid_monitor.py | 0/0 |  | 26 | 412
developaid_monitor_archive_cache.py | 0/0 |  | 3 | 27
developaid_monitor_contract_history.py | 0/0 |  | 6 | 208
developaid_monitor_contract_links.py | 0/0 |  | 8 | 332
developaid_monitor_contract_risk.py | 0/0 |  | 7 | 295
developaid_monitor_contracts.py | 0/0 |  | 14 | 708
developaid_monitor_crew.py | 0/0 |  | 3 | 75
developaid_monitor_daily.py | 0/0 |  | 17 | 151
developaid_monitor_dashboard.py | 0/0 |  | 58 | 1085
developaid_monitor_forecast.py | 0/0 |  | 8 | 65
developaid_monitor_header_confirmations.py | 0/0 |  | 2 | 84
developaid_monitor_ledger_lifetime.py | 0/0 |  | 5 | 177
developaid_monitor_ledgers.py | 0/0 |  | 19 | 990
developaid_monitor_manager.py | 0/0 |  | 13 | 278
developaid_monitor_merge.py | 0/0 |  | 8 | 68
developaid_monitor_native_bootstrap.py | 0/0 |  | 5 | 311
developaid_monitor_navigation.py | 0/0 |  | 1 | 60
developaid_monitor_original_archive.py | 0/0 |  | 3 | 68
developaid_monitor_pace.py | 0/0 |  | 4 | 252
developaid_monitor_page.py | 0/0 |  | 0 | 1746
developaid_monitor_physical_review.py | 0/0 |  | 1 | 147
developaid_monitor_python_profile.py | 0/0 |  | 1 | 25
developaid_monitor_readiness_editor.py | 0/0 |  | 0 | 58
developaid_monitor_reason.py | 0/0 |  | 1 | 42
developaid_monitor_retention.py | 0/0 |  | 3 | 52
developaid_monitor_scenarios.py | 0/0 |  | 3 | 172
developaid_monitor_schedule_graph.py | 0/0 |  | 5 | 187
developaid_monitor_statement_sources.py | 0/0 |  | 0 | 67
developaid_monitor_statement_union.py | 0/0 |  | 3 | 97
developaid_monitor_unspent.py | 0/0 |  | 11 | 108
developaid_monthly_budget.py | 0/0 |  | 15 | 260
developaid_monthly_budget_cache.py | 0/0 |  | 2 | 15
developaid_nonres_strategy.py | 0/11 | 502, 509, 510, 511, 514, 515, 516, 517 | 20 | 347
developaid_project_notes.py | 0/0 |  | 2 | 54
developaid_readiness_date_carry.py | 0/0 |  | 4 | 86
developaid_report_charts.py | 0/0 |  | 4 | 236
developaid_report_gantt.py | 0/0 |  | 10 | 555
developaid_report_mailing.py | 0/0 |  | 10 | 109
developaid_report_page.py | 0/0 |  | 4 | 142
developaid_report_schedule.py | 0/0 |  | 0 | 189
developaid_reports_access.py | 0/0 |  | 3 | 87
developaid_reports_build_state.py | 0/0 |  | 1 | 2
developaid_reports_cache_events.py | 0/0 |  | 2 | 23
developaid_reports_commentary.py | 0/0 |  | 1 | 65
developaid_reports_executive.py | 0/0 |  | 1 | 154
developaid_reports_finance.py | 0/0 |  | 3 | 170
developaid_reports_finance_table.py | 0/0 |  | 2 | 258
developaid_reports_inputs.py | 0/0 |  | 1 | 40
developaid_reports_market_jobs.py | 0/0 |  | 2 | 8
developaid_reports_preparation.py | 0/0 |  | 0 | 8
developaid_reports_published.py | 0/0 |  | 3 | 156
developaid_reports_published_transport.py | 0/0 |  | 1 | 76
developaid_reports_pwa.py | 0/0 |  | 0 | 94
developaid_reports_results.py | 0/0 |  | 2 | 102
developaid_reports_saved.py | 0/0 |  | 11 | 145
developaid_reports_saved_transport.py | 0/0 |  | 2 | 32
developaid_reports_source.py | 0/0 |  | 3 | 21
developaid_reports_timing.py | 0/0 |  | 0 | 22
developaid_schedule_audit.py | 0/0 |  | 0 | 5
developaid_schedule_completed_facts.py | 0/0 |  | 1 | 109
developaid_schedule_confirmation.py | 0/0 |  | 2 | 38
developaid_schedule_done.py | 0/0 |  | 3 | 9
developaid_schedule_elements.py | 0/0 |  | 1 | 149
developaid_schedule_gpr_forecast.py | 0/0 |  | 10 | 214
developaid_schedule_gpr_physical.py | 0/0 |  | 5 | 312
developaid_schedule_groups.py | 0/0 |  | 0 | 5
developaid_schedule_internal_weights.py | 0/0 |  | 1 | 30
developaid_schedule_physical.py | 0/0 |  | 3 | 202
developaid_schedule_physical_review.py | 0/0 |  | 2 | 94
developaid_schedule_plan_scenario.py | 0/0 |  | 1 | 93
developaid_schedule_readiness.py | 0/0 |  | 1 | 310
developaid_schedule_timeline.py | 0/0 |  | 3 | 203
developaid_schedule_versions.py | 0/0 |  | 1 | 86
developaid_schedule_visual.py | 0/0 |  | 2 | 153
developaid_schedule_work_fact.py | 0/0 |  | 4 | 72
developaid_site_height.py | 0/0 |  | 1 | 35
developaid_site_osm_map.py | 0/0 |  | 1 | 62
developaid_site_photos.py | 0/0 |  | 0 | 108
developaid_site_sunlight.py | 0/167 | 27, 42, 64, 65, 66, 67, 68, 73 | 8 | 362
developaid_statistics.py | 0/0 |  | 1 | 119
developaid_statistics_page.py | 0/0 |  | 3 | 265
developaid_v2.py | 0/0 |  | 19 | 57
developaid_v2_account_projects.py | 0/0 |  | 16 | 162
developaid_v2_form.py | 0/0 |  | 6 | 51
developaid_v2_result.py | 0/0 |  | 3 | 93
developaid_v2_upgrade.py | 0/0 |  | 4 | 168
docker-compose.yml | 0/0 |  | 0 | 2
document_client.js | 0/0 |  | 0 | 33
document_core_admission.py | 0/0 |  | 9 | 107
document_intake.py | 0/0 |  | 13 | 463
document_intake_protocol.py | 0/0 |  | 0 | 32
document_processing.py | 0/32 | 46, 47, 48, 50, 51, 55, 56, 68 | 2 | 27
document_source.py | 0/21 | 30, 31, 50, 51, 78, 82, 141, 143 | 1 | 113
education_ncs.py | 0/18 | 13, 27, 28, 30, 33, 37, 40, 41 | 2 | 6
engine/access_rights.py | 0/0 |  | 26 | 381
engine/agent.py | 0/117 | 25, 296, 435, 436, 438, 440, 494, 516 | 24 | 1438
engine/agent_routes.py | 0/4 | 1071, 1073, 1075, 1076 | 14 | 431
engine/book_constants.py | 0/0 |  | 3 | 0
engine/bot_telegram.py | 0/5 | 264, 885, 1062, 1064, 1066 | 44 | 1486
engine/bot_users.py | 0/0 |  | 26 | 732
engine/calc_routes.py | 0/0 |  | 5 | 17
engine/economics.py | 0/477 | 58, 66, 67, 68, 69, 78, 81, 82 | 8 | 56
engine/entry_price_ceiling.py | 0/19 | 186, 187, 188, 189, 191, 192, 199, 200 | 5 | 100
engine/financing.py | 6/530 | 35, 38, 39, 53, 54, 55, 57, 58 | 17 | 41
engine/glavapu.py | 5/225 | 27, 28, 29, 30, 35, 37, 43, 44 | 30 | 525
engine/inputs.py | 0/429 | 22, 41, 42, 54, 75, 76, 77, 109 | 31 | 139
engine/loan_term_pick.py | 0/0 |  | 8 | 52
engine/mo_calc.py | 31/524 | 32, 33, 34, 35, 36, 37, 38, 39 | 14 | 167
engine/monitor.py | 0/0 |  | 27 | 536
engine/monitor_cumulative.py | 0/6 | 465, 467, 468, 469, 470, 473 | 5 | 805
engine/monitor_native_bootstrap.py | 0/0 |  | 2 | 73
engine/norms.py | 36/530 | 76, 82, 84, 87, 119, 124, 127, 129 | 89 | 99
engine/nspd.py | 0/656 | 26, 27, 37, 39, 42, 67, 69, 72 | 64 | 554
engine/operating_model.py | 0/289 | 19, 21, 35, 37, 38, 40, 41, 43 | 4 | 40
engine/page_build.py | 0/23 | 22, 23, 24, 56, 113, 117, 129, 154 | 1 | 15
engine/page_js_calc.py | 0/0 |  | 4 | 527
engine/page_js_core.py | 0/0 |  | 4 | 454
engine/page_js_export_projects.py | 0/0 |  | 5 | 517
engine/page_js_inputs.py | 0/0 |  | 4 | 720
engine/page_js_land.py | 0/0 |  | 5 | 746
engine/page_js_mo_glavapu.py | 0/0 |  | 4 | 423
engine/page_js_phasing.py | 0/0 |  | 4 | 208
engine/page_js_plato.py | 0/0 |  | 4 | 242
engine/page_js_results.py | 0/0 |  | 4 | 575
engine/page_js_site_height.py | 0/0 |  | 2 | 55
engine/page_js_telegram.py | 0/0 |  | 4 | 107
engine/page_js_tep.py | 0/0 |  | 4 | 1489
engine/page_markup.py | 0/0 |  | 6 | 1120
engine/page_placeholders.py | 0/3 | 80, 85, 106 | 1 | 0
engine/page_styles.py | 0/1 | 16 | 5 | 505
engine/payments.py | 0/7 | 41, 42, 61, 64, 65, 81, 84 | 22 | 263
engine/phases.py | 0/999 | 17, 19, 22, 24, 26, 28, 29, 30 | 34 | 111
engine/report_pdf.py | 0/71 | 133, 134, 137, 139, 397, 399, 400, 401 | 24 | 1289
engine/report_teaser.py | 0/0 |  | 10 | 188
engine/reports.py | 0/901 | 24, 25, 27, 28, 30, 37, 39, 40 | 12 | 55
engine/review_demo.py | 0/0 |  | 18 | 257
engine/schedules.py | 0/200 | 18, 23, 24, 25, 26, 31, 35, 36 | 25 | 72
engine/site_height.py | 0/59 | 17, 18, 19, 20, 21, 22, 23, 30 | 4 | 8
engine/site_massing.py | 0/271 | 51, 52, 57, 66, 67, 68, 69, 73 | 28 | 43
engine/site_massing_blocks.py | 0/276 | 26, 27, 29, 30, 32, 35, 38, 39 | 9 | 26
engine/site_massing_layout.py | 0/512 | 26, 30, 31, 32, 34, 38, 40, 43 | 25 | 63
engine/site_massing_plan.py | 0/95 | 31, 33, 35, 36, 59, 94, 110, 112 | 8 | 33
engine/site_massing_variants.py | 0/544 | 52, 57, 58, 63, 66, 68, 70, 71 | 20 | 48
engine/site_sunlight.py | 0/0 |  | 0 | 43
engine/strategy_compare.py | 0/143 | 51, 57, 58, 60, 61, 67, 69, 74 | 5 | 88
engine/telegram_menu.py | 0/0 |  | 1 | 2
engine/telegram_result.py | 0/0 |  | 5 | 262
engine/tep_import.py | 6/383 | 17, 18, 20, 21, 22, 23, 24, 28 | 24 | 293
engine/tep_import_routes.py | 0/95 | 145, 146, 154, 158, 163, 166, 171, 192 | 6 | 92
engine/usage.py | 0/0 |  | 1 | 143
engine/vri_payment.py | 11/196 | 31, 40, 41, 42, 43, 45, 46, 50 | 10 | 26
engine/vri_tep.py | 5/398 | 16, 17, 18, 19, 20, 22, 23, 24 | 11 | 125
engine/xlsx_book_v4.py | 0/232 | 48, 56, 59, 70, 71, 72, 78, 79 | 19 | 62
engine/xlsx_book_v4_build.py | 0/701 | 23, 42, 43, 44, 49, 51, 52, 60 | 5 | 184
engine/xlsx_book_v4_capex.py | 0/172 | 21, 22, 23, 24, 25, 27, 28, 37 | 29 | 46
engine/xlsx_book_v4_debt_carry.py | 0/95 | 18, 19, 23, 32, 33, 44, 48, 50 | 7 | 12
engine/xlsx_book_v4_finance.py | 0/576 | 17, 18, 19, 33, 34, 36, 37, 38 | 109 | 88
engine/xlsx_book_v4_massing.py | 0/29 | 35, 37, 38, 39, 66, 67, 69, 70 | 4 | 16
engine/xlsx_book_v4_objects.py | 0/471 | 26, 27, 28, 29, 30, 31, 32, 34 | 31 | 74
engine/xlsx_book_v4_presentation.py | 0/158 | 34, 37, 44, 49, 320, 323, 325, 331 | 20 | 169
engine/xlsx_book_v4_products.py | 0/29 | 103, 110, 120, 129, 139, 142, 178, 180 | 12 | 7
engine/xlsx_book_v4_registry.py | 0/0 |  | 2 | 141
engine/xlsx_book_v4_sheets.py | 0/327 | 27, 34, 48, 50, 55, 68, 69, 75 | 22 | 55
engine/xlsx_book_v4_social.py | 0/248 | 21, 62, 69, 74, 85, 93, 96, 111 | 15 | 39
engine/xlsx_book_v4_xml.py | 0/115 | 15, 16, 17, 22, 24, 44, 45, 54 | 16 | 31
engine/xlsx_export.py | 0/0 |  | 1 | 159
engine/xlsx_model.py | 0/18 | 59, 66, 69, 77, 78, 85, 95, 96 | 3 | 75
frontend_reports/app.js | 0/0 |  | 0 | 67
frontend_reports/budget.js | 0/0 |  | 0 | 114
frontend_reports/executive.html | 0/0 |  | 0 | 111
frontend_reports/executive.js | 0/0 |  | 0 | 464
frontend_reports/index.html | 0/0 |  | 0 | 32
frontend_reports/offline.html | 0/0 |  | 0 | 4
frontend_reports/sw.js | 0/0 |  | 0 | 29
frontend_v2/account_projects.js | 0/0 |  | 0 | 86
frontend_v2/app.js | 0/0 |  | 0 | 359
frontend_v2/entry_layout.js | 0/0 |  | 0 | 271
frontend_v2/index.html | 0/0 |  | 0 | 210
frontend_v2/start_imports.js | 0/0 |  | 0 | 141
frontend_v2/sw.js | 0/0 |  | 0 | 30
frontend_v2/teaser_fallback.js | 0/0 |  | 0 | 11
frontend_v2/tep_sync.js | 0/0 |  | 0 | 68
frontend_v2/upgrade.js | 0/0 |  | 0 | 144
genplan_assets/@export-Dq7e_Rpm.js | 0/0 |  | 0 | 18
genplan_assets/@map-C8A16ZpL.js | 0/0 |  | 0 | 152
genplan_assets/@mui-Dy0laxMi.js | 0/0 |  | 0 | 104
genplan_assets/@mui-charts-MKNt4QlC.js | 0/0 |  | 0 | 20
genplan_assets/@mui-icons-BAApue2C.js | 0/0 |  | 0 | 1
genplan_assets/@react-D7li0Nm9.js | 0/0 |  | 0 | 8
genplan_assets/analysis-panel-Bp17MNRz.js | 0/0 |  | 0 | 2
genplan_assets/area-panel-D5vuUEJ8.js | 0/0 |  | 0 | 1
genplan_assets/calc-BTtvF0Z6.js | 0/0 |  | 0 | 43
genplan_assets/domain-CwUeX6RP.js | 0/0 |  | 0 | 17
genplan_assets/index-B0jIwkVO.js | 0/0 |  | 0 | 27
genplan_assets/map-page-CqxMR2K5.js | 0/0 |  | 0 | 9
genplan_assets/rolldown-runtime-QTnfLwEv.js | 0/0 |  | 0 | 1
glavapu_scenario.py | 0/117 | 88, 118, 133, 134, 139, 140, 142, 143 | 28 | 399
guide/__init__.py | 0/0 |  | 0 | 95
guide/ads_consent.html | 0/0 |  | 0 | 57
guide/assets/guide.js | 0/0 |  | 0 | 47
guide/consent.html | 0/0 |  | 0 | 78
guide/page.html | 0/0 |  | 0 | 268
guide/privacy.html | 0/0 |  | 0 | 105
hotel_presets.py | 0/96 | 53, 54, 63, 64, 82, 85, 88, 89 | 6 | 26
hotel_reference.py | 0/0 |  | 14 | 408
hotel_workbook.py | 0/412 | 39, 44, 45, 55, 56, 61, 92, 97 | 1 | 52
hotel_workbook_capex.py | 0/0 |  | 0 | 102
hotel_workbook_sensitivity.py | 0/0 |  | 0 | 35
ia_preview/__init__.py | 0/0 |  | 0 | 92
ia_preview/assets/boot_guard.js | 0/0 |  | 0 | 32
ia_preview/assets/overlay.js | 0/0 |  | 0 | 498
intake_evidence.py | 0/0 |  | 0 | 103
intake_qualification.py | 0/98 | 11, 12, 13, 14, 27, 34, 75, 76 | 2 | 25
krt_status.py | 0/0 |  | 0 | 27
land_rent_client.js | 0/0 |  | 0 | 290
main.py | 0/0 |  | 36 | 1036
main_legacy.py | 0/0 |  | 0 | 6
main_registry.py | 0/0 |  | 4 | 27
management_contour.py | 0/0 |  | 2 | 41
management_shell.py | 0/0 |  | 0 | 48
market-preview-acceptance.py | 0/0 |  | 0 | 181
market_search/api.py | 0/0 |  | 0 | 358
market_search/bnmap.py | 0/0 |  | 0 | 333
market_search/bnmap_ui.py | 0/0 |  | 0 | 263
market_search/board.py | 0/0 |  | 0 | 69
market_search/cabinet.py | 0/0 |  | 0 | 2590
market_search/candidates_v6.py | 0/0 |  | 0 | 67
market_search/cards.py | 0/0 |  | 0 | 34
market_search/chessboard.py | 0/0 |  | 0 | 193
market_search/contracting.py | 0/0 |  | 0 | 860
market_search/demand.py | 0/0 |  | 0 | 175
market_search/documents.py | 0/0 |  | 0 | 52
market_search/dynamics.py | 0/0 |  | 0 | 45
market_search/entities.py | 0/0 |  | 0 | 74
market_search/geo_resolution.py | 0/0 |  | 0 | 94
market_search/geocoder.py | 0/0 |  | 0 | 31
market_search/http.py | 0/0 |  | 0 | 60
market_search/installments.py | 0/0 |  | 0 | 38
market_search/installments_import.py | 0/0 |  | 0 | 108
market_search/krt_card_facts.py | 0/0 |  | 0 | 23
market_search/krt_catalogue_observation.py | 0/0 |  | 0 | 155
market_search/krt_decision_tep.py | 0/0 |  | 0 | 63
market_search/krt_decisions.py | 0/0 |  | 0 | 157
market_search/krt_map_data.py | 0/0 |  | 0 | 67
market_search/krt_open_sources.py | 0/0 |  | 0 | 223
market_search/krt_registry.py | 0/0 |  | 0 | 573
market_search/krt_requirements.py | 0/0 |  | 0 | 321
market_search/krt_tender_orders.py | 0/0 |  | 0 | 48
market_search/market_reference.py | 0/0 |  | 0 | 128
market_search/market_snapshot.py | 0/0 |  | 0 | 27
market_search/metrics.py | 0/0 |  | 0 | 344
market_search/narrative.py | 0/0 |  | 0 | 370
market_search/normalize.py | 0/0 |  | 0 | 94
market_search/official_price.py | 0/0 |  | 0 | 41
market_search/page_price.py | 0/0 |  | 0 | 33
market_search/plan.py | 0/0 |  | 0 | 102
market_search/price.py | 0/0 |  | 0 | 69
market_search/price_evidence.py | 0/0 |  | 0 | 94
market_search/price_hint.py | 0/0 |  | 0 | 34
market_search/price_hint_ui.py | 0/0 |  | 0 | 207
market_search/providers/__init__.py | 0/0 |  | 0 | 1
market_search/pulse.py | 0/0 |  | 0 | 696
market_search/pulse_page.py | 0/0 |  | 0 | 175
market_search/pulse_report_import.py | 0/0 |  | 0 | 425
market_search/pulse_russia.py | 0/0 |  | 0 | 193
market_search/pulse_upload.py | 0/0 |  | 0 | 72
market_search/recommendation.py | 0/0 |  | 0 | 56
market_search/region_market.py | 0/0 |  | 0 | 224
market_search/registry.py | 0/0 |  | 0 | 64
market_search/registry_data/moscow-2026-07.json | 0/0 |  | 0 | 742
market_search/registry_data/moscow-2026-08.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-2026-09.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-2026-10.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-cards-2026-08.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-cards-2026-09.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-cards-2026-10.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-deals-2026-08.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-deals-2026-09.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-deals-2026-10.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-dynamics-2026-07.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-dynamics-2026-08.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-dynamics-2026-09.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-dynamics-2026-10.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-installments-2026-09.json | 0/0 |  | 0 | 1357
market_search/registry_data/moscow-market-2026-07.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-market-2026-08.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-market-2026-09.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-market-2026-10.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-unmeasured-2026-08.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-unmeasured-2026-09.json | 0/0 |  | 0 | 1
market_search/registry_data/moscow-unmeasured-2026-10.json | 0/0 |  | 0 | 1
market_search/registry_import.py | 0/0 |  | 0 | 108
market_search/report_pace.py | 0/0 |  | 0 | 29
market_search/report_pdf.py | 0/0 |  | 0 | 44
market_search/sales_deck.py | 0/0 |  | 0 | 509
market_search/sales_dialogue.py | 0/0 |  | 0 | 40
market_search/sales_followups.py | 0/0 |  | 0 | 252
market_search/sales_questions.py | 0/0 |  | 0 | 168
market_search/sales_store.py | 0/0 |  | 0 | 34
market_search/salesroom.py | 0/0 |  | 0 | 487
market_search/segments.py | 0/0 |  | 0 | 55
market_search/service.py | 0/0 |  | 0 | 77
market_search/service_v6.py | 0/0 |  | 0 | 453
market_search/stage.py | 0/0 |  | 0 | 92
market_search/subject.py | 0/0 |  | 0 | 75
market_search/tep_check.py | 0/0 |  | 0 | 12
market_search/timing.py | 0/0 |  | 0 | 79
market_search/ui.py | 0/0 |  | 0 | 111
market_search/ui_v6.py | 0/0 |  | 0 | 157
market_search/verdict.py | 0/0 |  | 0 | 330
market_search/yandex_search.py | 0/0 |  | 0 | 101
mo_land_capacity.py | 0/30 | 41, 43, 59, 60, 61, 62, 63, 69 | 12 | 9
mo_rngp_reference.py | 0/0 |  | 20 | 228
mo_vri_benefits.py | 0/99 | 12, 13, 14, 15, 17, 18, 19, 20 | 2 | 11
mpt_bot_menu.py | 0/0 |  | 3 | 30
mpt_calc.py | 0/0 |  | 2 | 41
mpt_calculator.py | 2/218 | 66, 68, 70, 95, 96, 113, 115, 117 | 15 | 84
mpt_extension.py | 0/0 |  | 3 | 296
mpt_service.py | 0/0 |  | 0 | 60
native_land_rent_book.py | 0/0 |  | 7 | 58
normative_parameters.py | 0/0 |  | 5 | 331
normative_sources.py | 0/0 |  | 0 | 23
normatives_registry.py | 0/8 | 51, 52, 54, 79, 80, 876, 877, 881 | 38 | 847
office_results.py | 0/0 |  | 0 | 173
office_workbook.py | 0/997 | 40, 43, 44, 45, 46, 47, 48, 49 | 13 | 492
parking_norms.py | 0/216 | 76, 77, 78, 81, 82, 83, 84, 85 | 17 | 32
partial_tep.py | 0/30 | 5, 12, 16, 21, 33, 40, 42, 48 | 1 | 0
pdf_first_page_extension.py | 0/0 |  | 6 | 191
pdf_first_page_v2.py | 0/0 |  | 2 | 68
pdf_ocr.py | 0/0 |  | 4 | 204
plato_provider.py | 0/61 | 30, 45, 47, 100, 107, 109, 123, 131 | 2 | 16
plato_question.py | 0/0 |  | 10 | 144
presentation.py | 0/0 |  | 0 | 236
presets/КРТ_Варшавское_Нагатинская.json | 0/0 |  | 0 | 272
presets/КРТ_Нагатино.json | 0/0 |  | 0 | 181
presets/Румянцево.json | 0/0 |  | 0 | 348
project_knowledge.py | 0/0 |  | 2 | 106
project_preset.py | 0/0 |  | 12 | 334
project_regions.py | 0/9 | 29, 32, 33, 43, 45, 49, 54, 55 | 3 | 3
project_types.py | 0/2 | 10, 12 | 0 | 2
reference_data/education_ncs_2026.json | 0/0 |  | 0 | 311
reference_data/krt/nagatino_parcels.json | 0/0 |  | 0 | 207
reference_data/ocr/contracts_body_model.json | 0/0 |  | 0 | 8
reference_data/statistics/class_adjustments.json | 0/0 |  | 0 | 80
reference_data/statistics/developaid_cost_structure.json | 0/0 |  | 0 | 165
reference_data/statistics/external_benchmarks.json | 0/0 |  | 0 | 10
reference_data/statistics/normalized_benchmarks.json | 0/0 |  | 0 | 77
report_kpi_hints.py | 0/0 |  | 8 | 7
request_body.py | 0/0 |  | 8 | 12
site_chat_access.py | 0/0 |  | 1 | 30
site_massing_book.py | 0/0 |  | 5 | 84
site_position.py | 0/40 | 34, 35, 43, 45, 46, 48, 54, 58 | 4 | 7
teaser_card.py | 0/0 |  | 12 | 332
teaser_pdf.py | 0/0 |  | 8 | 565
telegram_intake_text.py | 0/0 |  | 4 | 36
telegram_user_registry.py | 0/0 |  | 0 | 126
templates/DevelopAid_model_v4.xlsx | 0/0 |  | 0 | 1
tep_progress_ui.py | 0/0 |  | 16 | 28
terms_glossary.py | 0/0 |  | 2 | 25
trusted_roots.py | 0/0 |  | 3 | 8
v4_book_polish.py | 0/163 | 47, 48, 49, 55, 56, 61, 62, 66 | 5 | 25
v4_dashboard.py | 0/416 | 42, 44, 46, 47, 48, 49, 50, 51 | 5 | 79
v4_entry_sheet.py | 0/193 | 33, 34, 38, 39, 41, 42, 46, 47 | 13 | 51
v4_land_rent.py | 3/475 | 23, 25, 26, 27, 28, 29, 30, 31 | 11 | 217
v4_nonres_sheet.py | 0/68 | 17, 19, 21, 22, 23, 27, 40, 59 | 0 | 16
v4_value_cache.py | 0/54 | 56, 60, 61, 62, 66, 70, 79, 81 | 11 | 9
vri_benefits.py | 0/103 | 38, 39, 43, 44, 51, 52, 55, 62 | 6 | 12
workbook_delivery.py | 0/0 |  | 0 | 60
xlsx_eval.py | 0/0 |  | 15 | 274
yandex_metrika.py | 0/0 |  | 11 | 81

## Территориальные таблицы

Модуль | Подтверждено / заполнено | Пустые ячейки (включая неприменимые) | Условные
---|---:|---:|---:
data/mo_vri_kd.csv | 0/56 | 0 | 0
data/mo_market_price.csv | 0/57 | 0 | 0
data/moscow_parking_k2.csv | 0/142 | 253 | 1
data/upks_oks_quarters.csv.gz | 0/11960 | 80557 | 0
