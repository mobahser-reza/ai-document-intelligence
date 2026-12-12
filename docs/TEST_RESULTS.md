# Test results

_Run 2026-12-12 on Windows 11, Python 3.13.14: `cd backend && pytest`_

**93 / 93 passed** in 28.2 s · failures: 0 · errors: 0. JUnit XML: [test-results.xml](test-results.xml).

| Module | Covers | Tests | Passed |
|---|---|---|---|
| `tests/test_api.py` | end-to-end API: upload of all types, status, results, pages, history, corrections, approve, duplicates, search, reconcile, reprocess failed, auth, rejected uploads, delete | 16 | 16 |
| `tests/test_extraction.py` | rule extractor, Claude extractor (mocked client), grounding / anti-hallucination, hybrid merge, LLM failure fallback | 10 | 10 |
| `tests/test_normalize_detect.py` | amount/date/currency parsing, file-type sniffing | 41 | 41 |
| `tests/test_processing.py` | digital PDF, OCR (scanned PDF, PNG, multi-frame TIFF), deskew, spreadsheets (xlsx/xls/csv), damaged and corrupted files | 15 | 15 |
| `tests/test_validation.py` | validation rules, duplicates, cross-verification logic | 11 | 11 |

Tests use a temporary SQLite database with jobs run inline. OCR runs the real RapidOCR engine on generated scans. The Claude client is mocked (no network, no cost); measured extraction quality is in [EVALUATION.md](EVALUATION.md).

## All tests

**tests/test_api.py**

- ✅ `test_auth_required` (0.65 s)
- ✅ `test_health` (0.05 s)
- ✅ `test_all_types_processed` (14.51 s)
- ✅ `test_document_detail_pages_history` (0.05 s)
- ✅ `test_list_and_filter_documents` (0.01 s)
- ✅ `test_rejects_invalid_uploads` (0.01 s)
- ✅ `test_corrupted_file_fails_and_can_be_reprocessed` (0.14 s)
- ✅ `test_truncated_pdf_is_recovered_but_flagged` (0.08 s)
- ✅ `test_correction_flow` (0.10 s)
- ✅ `test_line_item_correction_and_approve` (0.06 s)
- ✅ `test_duplicate_invoice_detected` (0.07 s)
- ✅ `test_invoice_list_filters_and_export` (0.06 s)
- ✅ `test_search_modes` (0.09 s)
- ✅ `test_reconciliation_endpoint` (0.30 s)
- ✅ `test_stats_and_file_download` (0.04 s)
- ✅ `test_delete_document` (0.10 s)

**tests/test_extraction.py**

- ✅ `test_rules_extract_all_fields` (0.00 s)
- ✅ `test_rules_missing_values_are_none_not_invented` (0.00 s)
- ✅ `test_rules_on_generated_pdfs` (0.01 s)
- ✅ `test_grounding_discards_hallucinated_values` (0.00 s)
- ✅ `test_claude_extractor_request_shape_and_parsing` (2.77 s)
- ✅ `test_claude_refusal_raises_unavailable` (0.00 s)
- ✅ `test_hybrid_falls_back_to_rules_when_llm_fails` (0.00 s)
- ✅ `test_hybrid_agreement_and_conflict` (0.00 s)
- ✅ `test_merge_keeps_rules_value_when_llm_missing` (0.00 s)
- ✅ `test_supplier_with_co_suffix_gets_company_confidence` (0.00 s)

**tests/test_normalize_detect.py**

- ✅ `test_parse_amount[1,234.56-1234.56]` (0.00 s)
- ✅ `test_parse_amount[1.234,56-1234.56]` (0.00 s)
- ✅ `test_parse_amount[$ 99-99.0]` (0.00 s)
- ✅ `test_parse_amount[USD 1,000.00-1000.0]` (0.00 s)
- ✅ `test_parse_amount[(250.00)--250.0]` (0.00 s)
- ✅ `test_parse_amount[-12.5--12.5]` (0.00 s)
- ✅ `test_parse_amount[1 234,50-1234.5]` (0.00 s)
- ✅ `test_parse_amount[12,5-12.5]` (0.00 s)
- ✅ `test_parse_amount[1,234,567-1234567.0]` (0.00 s)
- ✅ `test_parse_amount[\u20ac1.234.567-1234567.0]` (0.00 s)
- ✅ `test_parse_amount[42-42.0]` (0.00 s)
- ✅ `test_parse_amount[3.14159-3.1416]` (0.00 s)
- ✅ `test_parse_amount_rejects_ambiguous[None]` (0.00 s)
- ✅ `test_parse_amount_rejects_ambiguous[]` (0.00 s)
- ✅ `test_parse_amount_rejects_ambiguous[abc]` (0.00 s)
- ✅ `test_parse_amount_rejects_ambiguous[12,34,5]` (0.00 s)
- ✅ `test_parse_amount_rejects_ambiguous[1.2.3]` (0.00 s)
- ✅ `test_parse_amount_rejects_ambiguous[nan]` (0.00 s)
- ✅ `test_parse_amount_rejects_ambiguous[True]` (0.00 s)
- ✅ `test_parse_date[2024-03-14-2024-03-14]` (0.00 s)
- ✅ `test_parse_date[14/03/2024-2024-03-14]` (0.00 s)
- ✅ `test_parse_date[03/14/2024-2024-03-14]` (0.00 s)
- ✅ `test_parse_date[14 March 2024-2024-03-14]` (0.00 s)
- ✅ `test_parse_date[Mar 14, 2024-2024-03-14]` (0.00 s)
- ✅ `test_parse_date[Invoice Date: 5.1.2024-2024-01-05]` (0.00 s)
- ✅ `test_parse_date[14-03-24-2024-03-14]` (0.00 s)
- ✅ `test_parse_date[31/02/2024-None]` (0.00 s)
- ✅ `test_parse_date[no date here-None]` (0.00 s)
- ✅ `test_parse_date_ambiguous_uses_preference` (0.00 s)
- ✅ `test_detect_currency[Total USD 100-USD]` (0.00 s)
- ✅ `test_detect_currency[Grand total \u20ac 50-EUR]` (0.00 s)
- ✅ `test_detect_currency[\xa312.00-GBP]` (0.00 s)
- ✅ `test_detect_currency[Rs. 500-INR]` (0.00 s)
- ✅ `test_detect_currency[amount in euros-EUR]` (0.00 s)
- ✅ `test_detect_currency[no currency-None]` (0.00 s)
- ✅ `test_normalizers` (0.00 s)
- ✅ `test_sniff_accepts_matching_types` (0.00 s)
- ✅ `test_sniff_rejects[MZ\x90\x00-.exe]` (0.00 s)
- ✅ `test_sniff_rejects[%PDF-1.4-.png]` (0.00 s)
- ✅ `test_sniff_rejects[\x00\x01\x02garbage-.pdf]` (0.00 s)
- ✅ `test_sniff_rejects[\x00\x00binary-.csv]` (0.00 s)

**tests/test_processing.py**

- ✅ `test_digital_pdf_text` (0.01 s)
- ✅ `test_multi_page_pdf_segmentation` (0.01 s)
- ✅ `test_scanned_pdf_uses_ocr` (2.30 s)
- ✅ `test_image_ocr_png` (1.90 s)
- ✅ `test_multi_frame_tiff` (3.83 s)
- ✅ `test_ocr_preprocess_deskews` (0.05 s)
- ✅ `test_layout_lines_preserves_columns` (0.00 s)
- ✅ `test_xlsx_multiple_sheets` (0.05 s)
- ✅ `test_xls_and_csv` (0.03 s)
- ✅ `test_header_mapping_synonyms` (0.00 s)
- ✅ `test_truncated_pdf_is_repaired_and_flagged` (0.01 s)
- ✅ `test_unrecoverable_pdf` (0.01 s)
- ✅ `test_corrupted_files_raise_clean_error[garbage.png-<lambda>]` (0.00 s)
- ✅ `test_corrupted_files_raise_clean_error[fake.xlsx-<lambda>]` (0.00 s)
- ✅ `test_corrupted_files_raise_clean_error[empty.csv-<lambda>]` (0.00 s)

**tests/test_validation.py**

- ✅ `test_valid_invoice_has_no_issues` (0.00 s)
- ✅ `test_missing_fields` (0.00 s)
- ✅ `test_total_mismatch` (0.00 s)
- ✅ `test_tolerates_rounding` (0.00 s)
- ✅ `test_small_error_on_large_invoice_is_caught` (0.00 s)
- ✅ `test_line_items_mismatch` (0.00 s)
- ✅ `test_numeric_sanity_rules` (0.00 s)
- ✅ `test_low_confidence_flags_review` (0.00 s)
- ✅ `test_duplicate_detection` (0.00 s)
- ✅ `test_reconcile_pdf_vs_excel` (0.00 s)
- ✅ `test_reconcile_fallback_match_on_supplier_date_total` (0.00 s)
