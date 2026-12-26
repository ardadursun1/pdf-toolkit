"""All user-facing texts (Turkish + English) live here.

Usage::

    from pdftoolkit import strings
    strings.set_language("tr")
    strings.get("app_title")
"""

DEFAULT_LANGUAGE = "en"
SUPPORTED_LANGUAGES = ("en", "tr")

_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "app_title": "PDF Toolkit",
        "tab_compress": "Compress",
        "tab_merge": "Merge",
        "tab_split": "Split",
        "tab_pages": "Pages",
        "tab_convert": "Convert",
        "tab_security": "Security",
        "tab_watermark": "Watermark",
        "theme_label": "Theme",
        "theme_system": "System",
        "theme_light": "Light",
        "theme_dark": "Dark",
        "language_label": "Language",
        "language_system": "System",
        "language_en": "English",
        "language_tr": "Türkçe",
        "drop_hint": "Drag and drop a PDF file here",
        "browse_button": "Choose PDF…",
        "file_dialog_title": "Choose a PDF file",
        "file_dialog_filter": "PDF files (*.pdf)",
        "output_folder_dialog_title": "Choose output folder",
        "file_info_summary": "{name} — {pages} pages · {size}",
        "single_file_notice": "Only one file is supported at a time; the first PDF was selected.",
        "preset_group_title": "Compression Level",
        "preset_low_label": "Low — High quality, modest reduction (200 DPI)",
        "preset_medium_label": "Medium — Balanced quality and size (150 DPI)",
        "preset_high_label": "High — Smallest size, softer images (100 DPI)",
        "preset_target_size_label": "Target size:",
        "unit_mb": "MB",
        "unit_kb": "KB",
        "compress_file_dialog_title": "Choose PDF files to compress",
        "compress_add_pdfs_button": "Add PDFs…",
        "compress_add_folder_button": "Add Folder…",
        "compress_folder_dialog_title": "Choose a folder containing PDF files",
        "compress_empty_folder_notice": "No PDF files were found in the selected folder.",
        "compress_queue_summary": "{files} files queued · Total {size}",
        "compress_queue_item_valid": "{index}. {name} — {pages} pages · {size}",
        "compress_queue_item_invalid": "{index}. {name} — {error}",
        "compress_added_status": "Added {count} PDF file(s) to queue.",
        "compress_partial_rejected": (
            "Added {added} file(s); {rejected} non-PDF item(s) skipped ({last_error})"
        ),
        "compress_queue_has_warnings": (
            "Queued {count} PDF file(s) ({warnings} with read issues will be reported in batch)."
        ),
        "compress_batch_output_same_folders": (
            "Target: Each file's own folder (<name>_compressed.pdf)"
        ),
        "compress_batch_output_custom_folder": "Target folder: {path} ({count} files)",
        "target_result_met_headline": (
            "Target reached (≤ {target}) — Original: {original} → New: {compressed} "
            "({savings}% saved)"
        ),
        "target_result_already_under_headline": (
            "File is already under target size ({original} ≤ {target}); no new file was created."
        ),
        "target_result_floor_headline": (
            "Could not reach {target} above quality floor (72 DPI / Q45) — "
            "Best result saved: {original} → {compressed} ({savings}% saved)"
        ),
        "target_result_floor_skipped_headline": (
            "Could not reach {target} and file could not be reduced further; "
            "no new file was created."
        ),
        "target_result_meta": (
            "Selected: {dpi} DPI / JPEG Q{quality} · Attempts: {attempts} · Output: {name}"
        ),
        "target_result_attempts_only": "Attempts: {attempts}",
        "batch_result_summary": (
            "Batch complete — Succeeded: {succeeded} · Skipped: {skipped} · Failed: {failed}"
        ),
        "batch_result_size_summary": ("Total size: {original} → {compressed} ({savings}% saved)"),
        "batch_files_title": "Per-file results",
        "batch_item_succeeded": ("✓ {source} → {output} ({original} → {compressed}, -{savings}%)"),
        "batch_item_target_unmet": (
            "⚠ {source} → {output} ({original} → {compressed}, floor 72 DPI / Q45)"
        ),
        "batch_item_skipped_optimized": "• {source} — Already optimized (no file created)",
        "batch_item_skipped_under_target": "• {source} — Already under target ({size})",
        "batch_item_failed": "✕ {source} — {error}",
        "output_group_title": "Output",
        "output_path_label": "Target: {path}",
        "output_path_placeholder": "Output path will appear here once a PDF is selected",
        "change_folder_button": "Change folder…",
        "compress_button": "Compress",
        "cancel_button": "Cancel",
        "status_preparing": "Preparing…",
        "status_compressing": "Compressing… ({done}/{total})",
        "status_cancelling": "Cancelling…",
        "status_cancelled": "Cancelled.",
        "result_group_title": "Result",
        "result_size_summary": "Original: {original} → New: {compressed} ({savings}% saved)",
        "result_images_summary": (
            "Images — Processed: {processed} · Unchanged: {unchanged} · Skipped: {skipped}"
        ),
        "result_output_file": "Output file: {name}",
        "result_already_optimized": "This file is already optimized; no new file was created.",
        "show_in_folder_button": "Show in folder",
        "warnings_title": "Warnings",
        "warning_item": "⚠ {warning}",
        "warning_digital_signature": (
            "This PDF contains a digital signature. The signature in the compressed copy "
            "may be invalid; your original file was kept untouched."
        ),
        "warning_encryption_removed": (
            "Permission restrictions (owner password) from the original PDF were removed "
            "in the compressed copy."
        ),
        "warning_pdfa": (
            "This document uses an archival format (PDF/A); strict PDF/A compliance "
            "may be affected by compression."
        ),
        "details_title": "Details",
        "reason_item": "• {reason}: {count}",
        "reason_dpi_below_target": "Resolution is already at or below target DPI, kept as-is",
        "reason_not_smaller": "Re-encoding did not reduce size, original kept",
        "reason_smask_matte": "Transparency mask uses special Matte pre-blending, skipped",
        "reason_smask_in_data": "Transparency mask is embedded in image data, skipped",
        "reason_smask_shared": "Transparency mask is shared across multiple images, skipped",
        "reason_smask_unsupported": "Unsupported transparency mask format, skipped",
        "reason_mask": "Contains explicit or color-key mask, skipped",
        "reason_imagemask": "Stencil image mask (ImageMask), skipped",
        "reason_1bit": "1-bit monochrome image, skipped",
        "reason_jbig2": "JBIG2 compressed image, skipped",
        "reason_ccitt": "CCITT fax compressed image, skipped",
        "reason_unsupported_filter": "Unsupported image filter (JPX/JPEG2000, etc.), skipped",
        "reason_indexed": "Indexed (palette) color space, skipped",
        "reason_cmyk": "CMYK print color space, skipped",
        "reason_unknown_colorspace": "Unsupported color space, skipped",
        "reason_decode_array": "Contains custom color Decode array, skipped",
        "reason_unsupported_bit_depth": "Non-8-bit color depth, skipped",
        "reason_invalid_image": "Invalid image metadata, skipped",
        "reason_invalid_dimensions": "Invalid or excessively large image dimensions, skipped",
        "reason_placement_unknown": "On-page placement size could not be determined, skipped",
        "reason_non_page_usage": ("Used in annotations, patterns, or custom font glyphs, skipped"),
        "reason_decode_error": "Image data could not be decoded, skipped",
        "reason_unknown": "Other reason ({code})",
        "error_not_pdf": "Only PDF files are supported.",
        "error_not_found": "File not found: {name}",
        "error_access": (
            "The file cannot be read. Check permissions or close other programs using it: {name}"
        ),
        "error_encrypted": "This PDF is password protected: {name}",
        "error_corrupted": "This file is not a valid PDF or is corrupted: {name}",
        "error_write": (
            "Could not write output file ({name}). Check folder permissions and disk space, "
            "or choose another folder using 'Change folder…'."
        ),
        "error_insufficient_files": "Please add at least 2 PDF files to merge.",
        "error_empty_page_range": "Please enter at least one page or range (e.g. 1-3, 5).",
        "error_invalid_page_range": (
            "Invalid page range. Check page numbers and format (e.g. 1-3, 5)."
        ),
        "error_invalid_page_range_with_max": (
            "Invalid page range. Enter pages between 1 and {max_page} (e.g. 1-3, 5)."
        ),
        "error_invalid_page_edit": (
            "Invalid page selection or rotation. At least one valid page must remain."
        ),
        "error_invalid_target_size": (
            "Invalid target size. Please enter a positive target file size."
        ),
        "error_invalid_image": "Unsupported or corrupted image file: {name}",
        "error_invalid_password": "Invalid or empty password: {name}",
        "error_invalid_watermark": "Invalid watermark or page number settings.",
        "error_cannot_delete_all_pages": (
            "Cannot delete all pages; at least 1 page must remain in the document."
        ),
        "error_unexpected": "An unexpected error occurred while reading: {name}",
        "error_unexpected_general": "An unexpected error occurred.",
        "error_details_title": "Error details",
        "copy_error_button": "Copy to clipboard",
        "copied_error_button": "Copied",
        "merge_drop_hint": "Drag and drop PDF files here",
        "merge_add_button": "Add PDFs…",
        "merge_file_dialog_title": "Choose PDF files to merge",
        "merge_files_group_title": "Files to Merge",
        "merge_list_empty": "Add at least 2 PDF files to merge.",
        "merge_list_summary": "{files} files · {pages} total pages",
        "merge_item_label": "{index}. {name} — {pages} pages · {size}",
        "merge_added_status": "Added {count} PDF file(s).",
        "merge_partial_rejected": (
            "Added {added} file(s); {rejected} file(s) skipped ({last_error})"
        ),
        "move_up_button": "Move Up",
        "move_down_button": "Move Down",
        "remove_selected_button": "Remove Selected",
        "clear_list_button": "Clear List",
        "merge_output_placeholder": "Output path will appear here once PDFs are added",
        "merge_button": "Merge",
        "status_merging": "Merging… ({done}/{total})",
        "merge_result_summary": "Merged {files} files · {pages} total pages ({size})",
        "split_mode_group_title": "Split Mode",
        "split_mode_ranges_label": "Page ranges (each range becomes a separate PDF)",
        "split_ranges_placeholder": "e.g. 1-3, 5, 8-10",
        "split_mode_every_page_label": "Extract every page into a separate PDF",
        "split_mode_every_n_label": "Split every N pages:",
        "split_every_n_suffix": " pages",
        "split_output_folder_label": "Folder: {path}",
        "split_output_placeholder": "Output folder will appear here once a PDF is selected",
        "split_output_preview": "Will create {count} PDF file(s) (e.g. {example})",
        "split_button": "Split",
        "status_splitting": "Splitting… ({done}/{total})",
        "split_result_summary": "Created {count} PDF files ({size} total)",
        "split_result_folder": "Output folder: {path}",
        "split_files_title": "Created files",
        "pages_group_title": "Pages",
        "pages_empty_hint": "Select a PDF to preview, rotate, reorder, or delete pages.",
        "pages_live_summary": (
            "Keeping {kept}/{total} pages · Deleted: {removed} · Rotated: {rotated} · {order}"
        ),
        "pages_order_original": "Original order",
        "pages_order_changed": "Reordered",
        "pages_preview_loading": "Rendering previews… ({done}/{total})",
        "pages_preview_unavailable": "Page thumbnails unavailable; showing numbered cards.",
        "pages_card_label": "Page {page}",
        "pages_card_rotated_label": "Page {page} ({degrees}°)",
        "rotate_left_button": "Rotate Left (-90°)",
        "rotate_right_button": "Rotate Right (+90°)",
        "move_earlier_button": "Move Earlier",
        "move_later_button": "Move Later",
        "delete_pages_button": "Delete",
        "reset_pages_button": "Reset",
        "save_pages_button": "Save",
        "status_saving_pages": "Saving pages… ({done}/{total})",
        "pages_result_summary": (
            "Saved {pages} pages ({size}) · Deleted: {removed} · Rotated: {rotated} · {order}"
        ),
        "convert_mode_group_title": "Conversion Mode",
        "convert_mode_images_to_pdf": "Images → PDF",
        "convert_mode_pdf_to_images": "PDF → Images",
        "convert_images_drop_hint": "Drag and drop image files here",
        "convert_images_add_button": "Add Images…",
        "convert_images_dialog_title": "Choose image files",
        "convert_images_dialog_filter": (
            "Image files (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff)"
        ),
        "convert_images_group_title": "Images to Convert",
        "convert_images_list_empty": "Add one or more images (JPG, PNG, WebP, BMP, TIFF).",
        "convert_images_list_summary": "{count} image(s) queued · Total {size}",
        "convert_image_item_label": "{index}. {name} · {size}",
        "convert_images_added_status": "Added {count} image file(s).",
        "convert_images_partial_rejected": (
            "Added {added} image(s); {rejected} item(s) skipped ({last_error})"
        ),
        "convert_page_size_label": "Page size:",
        "convert_page_size_fit": "Fit image",
        "convert_page_size_a4": "A4",
        "convert_page_size_letter": "Letter",
        "convert_images_output_placeholder": "Output path will appear here once images are added",
        "convert_create_pdf_button": "Create PDF",
        "status_creating_pdf": "Creating PDF… ({done}/{total})",
        "convert_images_result_summary": "Created {pages}-page PDF ({size})",
        "convert_pdf_options_group_title": "Export Settings",
        "convert_format_label": "Format:",
        "convert_format_png": "PNG",
        "convert_format_jpeg": "JPEG",
        "convert_dpi_label": "DPI:",
        "convert_ranges_label": "Page range (optional):",
        "convert_ranges_placeholder": "Blank = all pages (e.g. 1-3, 5)",
        "convert_export_preview": "Will export {count} {fmt} file(s) (e.g. {example})",
        "convert_export_images_button": "Export Images",
        "status_exporting_images": "Exporting images… ({done}/{total})",
        "convert_pdf_result_summary": "Exported {count} image file(s) ({size} total)",
        "convert_exported_files_title": "Exported files",
        "security_mode_group_title": "Security && Metadata Mode",
        "security_mode_protect": "Protect",
        "security_mode_unlock": "Unlock",
        "security_mode_metadata": "Clean Metadata",
        "security_mode_flatten": "Flatten",
        "security_encrypted_file_summary": "{name} — Password protected · {size}",
        "security_user_password_label": "User password (open):",
        "security_user_password_placeholder": "Password required to open PDF",
        "security_owner_password_label": "Owner password (optional):",
        "security_owner_password_placeholder": "Optional permissions password",
        "security_source_password_label": "Current password:",
        "security_source_password_placeholder": "Required to re-encrypt locked PDF",
        "security_show_passwords": "Show passwords",
        "security_permissions_label": "Permissions:",
        "security_perm_print": "Allow printing",
        "security_perm_copy": "Allow copying text/images",
        "security_perm_modify": "Allow modifying document",
        "security_protect_button": "Protect PDF",
        "status_protecting": "Encrypting PDF…",
        "security_protect_result_summary": "PDF encrypted with AES-256 ({size})",
        "security_unlock_password_label": "Password:",
        "security_unlock_password_placeholder": "Enter PDF password",
        "security_unlock_unencrypted_hint": (
            "This PDF is not password protected; unlocking will be skipped."
        ),
        "security_unlock_button": "Unlock PDF",
        "status_unlocking": "Unlocking PDF…",
        "security_unlock_result_summary": "PDF unlocked ({size})",
        "security_unlock_skipped": "This PDF is not encrypted; no new file was created.",
        "security_metadata_password_label": "Password (for locked PDF):",
        "security_read_metadata_button": "Read Metadata",
        "security_metadata_empty": "No DocInfo or XMP metadata found.",
        "security_metadata_locked_hint": (
            "PDF is password protected. Enter the password and click 'Read Metadata'."
        ),
        "security_metadata_xmp_present": "Present (will be removed)",
        "security_metadata_xmp_absent": "None",
        "security_clean_metadata_button": "Clean Metadata",
        "status_cleaning_metadata": "Cleaning metadata…",
        "security_clean_result_summary": (
            "Cleaned metadata ({size}) · Fields removed: {removed} · XMP removed: {xmp}"
        ),
        "security_flatten_forms_cb": "Flatten form fields",
        "security_flatten_annotations_cb": "Flatten annotations (preserves links)",
        "security_flatten_select_one_hint": "Select at least one option to flatten.",
        "security_flatten_password_label": "Password (for locked PDF):",
        "security_flatten_button": "Flatten PDF",
        "status_flattening": "Flattening PDF…",
        "security_flatten_result_summary": (
            "Flattened {pages} page(s) ({size}) · Forms: {forms} · Annotations: {annotations}"
        ),
        "security_flatten_skipped": (
            "No matching form fields or annotations were found; no new file was created."
        ),
        "security_yes": "Yes",
        "security_no": "No",
        "meta_title": "Title",
        "meta_author": "Author",
        "meta_subject": "Subject",
        "meta_keywords": "Keywords",
        "meta_creator": "Creator",
        "meta_producer": "Producer",
        "meta_creation_date": "Creation Date",
        "meta_mod_date": "Modified Date",
        "meta_xmp": "XMP Metadata",
        "watermark_mode_group_title": "Watermark && Page Numbers",
        "watermark_mode_text": "Text Watermark",
        "watermark_mode_image": "Image Watermark",
        "watermark_mode_page_numbers": "Page Numbers",
        "watermark_text_label": "Text:",
        "watermark_text_placeholder": "CONFIDENTIAL",
        "watermark_position_label": "Position:",
        "watermark_font_size_label": "Font size:",
        "watermark_opacity_label": "Opacity:",
        "watermark_angle_label": "Angle:",
        "watermark_color_label": "Color:",
        "watermark_image_label": "Image:",
        "watermark_choose_image_button": "Choose image…",
        "watermark_image_dialog_title": "Choose a watermark image",
        "watermark_image_dialog_filter": (
            "Image files (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff)"
        ),
        "watermark_no_image_selected": "No image selected",
        "watermark_scale_label": "Scale:",
        "watermark_format_label": "Format:",
        "watermark_start_number_label": "Start number:",
        "watermark_margin_label": "Margin:",
        "watermark_page_ranges_label": "Page range (optional):",
        "watermark_page_ranges_placeholder": "All pages (e.g. 1-3, 5)",
        "pos_center": "Center",
        "pos_top_left": "Top Left",
        "pos_top_center": "Top Center",
        "pos_top_right": "Top Right",
        "pos_bottom_left": "Bottom Left",
        "pos_bottom_center": "Bottom Center",
        "pos_bottom_right": "Bottom Right",
        "page_num_fmt_number_only": "1, 2, 3",
        "page_num_fmt_page_of_total": "1 / 10",
        "page_num_fmt_dashed": "- 1 -",
        "color_gray": "Gray",
        "color_black": "Black",
        "color_red": "Red",
        "color_blue": "Blue",
        "color_green": "Green",
        "watermark_empty_text_error": "Please enter watermark text.",
        "watermark_no_image_error": "Please choose a valid watermark image file.",
        "watermark_run_text_button": "Apply Text Watermark",
        "watermark_run_image_button": "Apply Image Watermark",
        "watermark_run_numbers_button": "Add Page Numbers",
        "watermark_working_text": "Applying text watermark… ({done}/{total})",
        "watermark_working_image": "Applying image watermark… ({done}/{total})",
        "watermark_working_numbers": "Adding page numbers… ({done}/{total})",
        "watermark_result_text": "Text watermark applied to {modified}/{total} pages ({size})",
        "watermark_result_image": "Image watermark applied to {modified}/{total} pages ({size})",
        "watermark_result_numbers": "Numbered {numbered}/{total} pages ({size})",
    },
    "tr": {
        "app_title": "PDF Toolkit",
        "tab_compress": "Sıkıştır",
        "tab_merge": "Birleştir",
        "tab_split": "Böl",
        "tab_pages": "Sayfalar",
        "tab_convert": "Dönüştür",
        "tab_security": "Güvenlik",
        "tab_watermark": "Filigran",
        "theme_label": "Tema",
        "theme_system": "Sistem",
        "theme_light": "Açık",
        "theme_dark": "Koyu",
        "language_label": "Dil",
        "language_system": "Sistem",
        "language_en": "English",
        "language_tr": "Türkçe",
        "drop_hint": "PDF dosyasını buraya sürükleyip bırakın",
        "browse_button": "PDF seç…",
        "file_dialog_title": "Bir PDF dosyası seçin",
        "file_dialog_filter": "PDF dosyaları (*.pdf)",
        "output_folder_dialog_title": "Çıktı klasörünü seçin",
        "file_info_summary": "{name} — {pages} sayfa · {size}",
        "single_file_notice": "Tek seferde yalnızca bir dosya destekleniyor; ilk PDF seçildi.",
        "preset_group_title": "Sıkıştırma Seviyesi",
        "preset_low_label": "Düşük — Yüksek kalite, daha az küçülme (200 DPI)",
        "preset_medium_label": "Orta — Dengeli kalite ve boyut (150 DPI)",
        "preset_high_label": "Yüksek — En küçük boyut, görseller yumuşar (100 DPI)",
        "preset_target_size_label": "Hedef boyut:",
        "unit_mb": "MB",
        "unit_kb": "KB",
        "compress_file_dialog_title": "Sıkıştırılacak PDF dosyalarını seçin",
        "compress_add_pdfs_button": "PDF ekle…",
        "compress_add_folder_button": "Klasör ekle…",
        "compress_folder_dialog_title": "PDF dosyalarını içeren klasörü seçin",
        "compress_empty_folder_notice": "Seçilen klasörde PDF dosyası bulunamadı.",
        "compress_queue_summary": "Kuyrukta {files} dosya · Toplam {size}",
        "compress_queue_item_valid": "{index}. {name} — {pages} sayfa · {size}",
        "compress_queue_item_invalid": "{index}. {name} — {error}",
        "compress_added_status": "Kuyruğa {count} PDF dosyası eklendi.",
        "compress_partial_rejected": (
            "{added} dosya eklendi; {rejected} PDF olmayan öğe atlandı ({last_error})"
        ),
        "compress_queue_has_warnings": (
            "{count} PDF kuyruğa alındı ({warnings} okunamayan dosya toplu sonuçta raporlanacak)."
        ),
        "compress_batch_output_same_folders": (
            "Hedef: Her dosyanın kendi klasörü (<ad>_compressed.pdf)"
        ),
        "compress_batch_output_custom_folder": "Hedef klasör: {path} ({count} dosya)",
        "target_result_met_headline": (
            "Hedefe ulaşıldı (≤ {target}) — Orijinal: {original} → Yeni: {compressed} "
            "(%{savings} tasarruf)"
        ),
        "target_result_already_under_headline": (
            "Dosya zaten hedef boyutun altında ({original} ≤ {target}); yeni dosya oluşturulmadı."
        ),
        "target_result_floor_headline": (
            "Kalite tabanı (72 DPI / Q45) üzerinde {target} hedefine ulaşılamadı — "
            "En küçük sonuç kaydedildi: {original} → {compressed} (%{savings} tasarruf)"
        ),
        "target_result_floor_skipped_headline": (
            "{target} hedefine ulaşılamadı ve dosya daha fazla küçültülemedi; "
            "yeni dosya oluşturulmadı."
        ),
        "target_result_meta": (
            "Seçilen: {dpi} DPI / JPEG Q{quality} · Deneme: {attempts} · Çıktı: {name}"
        ),
        "target_result_attempts_only": "Deneme: {attempts}",
        "batch_result_summary": (
            "Toplu işlem tamamlandı — Başarılı: {succeeded} · Atlanan: {skipped} · Hatalı: {failed}"
        ),
        "batch_result_size_summary": (
            "Toplam boyut: {original} → {compressed} (%{savings} tasarruf)"
        ),
        "batch_files_title": "Dosya bazlı sonuçlar",
        "batch_item_succeeded": ("✓ {source} → {output} ({original} → {compressed}, -%{savings})"),
        "batch_item_target_unmet": (
            "⚠ {source} → {output} ({original} → {compressed}, taban 72 DPI / Q45)"
        ),
        "batch_item_skipped_optimized": "• {source} — Zaten optimize (dosya oluşturulmadı)",
        "batch_item_skipped_under_target": "• {source} — Zaten hedefin altında ({size})",
        "batch_item_failed": "✕ {source} — {error}",
        "output_group_title": "Çıktı",
        "output_path_label": "Hedef: {path}",
        "output_path_placeholder": "PDF seçildiğinde çıktı yolu burada gösterilir",
        "change_folder_button": "Klasörü değiştir…",
        "compress_button": "Sıkıştır",
        "cancel_button": "İptal",
        "status_preparing": "Hazırlanıyor…",
        "status_compressing": "Sıkıştırılıyor… ({done}/{total})",
        "status_cancelling": "İptal ediliyor…",
        "status_cancelled": "İptal edildi.",
        "result_group_title": "Sonuç",
        "result_size_summary": "Orijinal: {original} → Yeni: {compressed} (%{savings} tasarruf)",
        "result_images_summary": (
            "Görseller — İşlenen: {processed} · Değişmeyen: {unchanged} · Atlanan: {skipped}"
        ),
        "result_output_file": "Çıktı dosyası: {name}",
        "result_already_optimized": "Bu dosya zaten optimize, yeni dosya oluşturulmadı.",
        "show_in_folder_button": "Klasörde göster",
        "warnings_title": "Uyarılar",
        "warning_item": "⚠ {warning}",
        "warning_digital_signature": (
            "Bu PDF dijital imza içeriyor. Sıkıştırılmış kopyadaki dijital imza geçersiz "
            "olabilir; orijinal dosyanız korundu."
        ),
        "warning_encryption_removed": (
            "Orijinal belgedeki izin kısıtlamaları (sahip parolası) sıkıştırılmış kopyada "
            "kaldırıldı."
        ),
        "warning_pdfa": (
            "Bu belge arşiv biçimindedir (PDF/A); sıkıştırma işlemi PDF/A uyumluluğunu "
            "etkileyebilir."
        ),
        "details_title": "Ayrıntılar",
        "reason_item": "• {reason}: {count}",
        "reason_dpi_below_target": "Çözünürlük zaten hedef DPI altında veya yakınında, dokunulmadı",
        "reason_not_smaller": "Yeniden sıkıştırma boyutu küçültmedi, orijinali korundu",
        "reason_smask_matte": "Şeffaflık maskesi özel kodlanmış, atlandı",
        "reason_smask_in_data": "Görsel verisi içinde gömülü şeffaflık maskesi var, atlandı",
        "reason_smask_shared": "Şeffaflık maskesi birden fazla görselce paylaşılıyor, atlandı",
        "reason_smask_unsupported": "Desteklenmeyen şeffaflık maskesi biçimi, atlandı",
        "reason_mask": "Keskin veya renk anahtarlı maske içeriyor, atlandı",
        "reason_imagemask": "Damga maskesi (ImageMask), atlandı",
        "reason_1bit": "1-bit siyah-beyaz görsel, atlandı",
        "reason_jbig2": "JBIG2 sıkıştırmalı görsel, atlandı",
        "reason_ccitt": "CCITT faks sıkıştırmalı görsel, atlandı",
        "reason_unsupported_filter": "Desteklenmeyen görsel filtresi (JPX/JPEG2000 vb.), atlandı",
        "reason_indexed": "Paletli (Indexed) renk uzayı, atlandı",
        "reason_cmyk": "CMYK baskı renk uzayı, atlandı",
        "reason_unknown_colorspace": "Desteklenmeyen renk uzayı, atlandı",
        "reason_decode_array": "Özel renk dönüşüm dizisi (Decode) içeriyor, atlandı",
        "reason_unsupported_bit_depth": "8-bit dışındaki renk derinliği, atlandı",
        "reason_invalid_image": "Geçersiz görsel üst verisi, atlandı",
        "reason_invalid_dimensions": "Geçersiz veya aşırı büyük görsel boyutu, atlandı",
        "reason_placement_unknown": "Sayfa içi yerleşim boyutu hesaplanamadı, atlandı",
        "reason_non_page_usage": (
            "Açıklama, desen veya özel yazı tipi glifinde kullanılıyor, atlandı"
        ),
        "reason_decode_error": "Görsel verisi okunamadı, atlandı",
        "reason_unknown": "Diğer neden ({code})",
        "error_not_pdf": "Yalnızca PDF dosyaları destekleniyor.",
        "error_not_found": "Dosya bulunamadı: {name}",
        "error_access": (
            "Dosya okunamıyor. İzinleri kontrol edin veya dosyayı kullanan "
            "programları kapatın: {name}"
        ),
        "error_encrypted": "Bu PDF parola korumalı: {name}",
        "error_corrupted": "Bu dosya geçerli bir PDF değil veya bozuk: {name}",
        "error_write": (
            "Çıktı dosyası yazılamadı ({name}). Klasörde yazma izni olduğundan ve "
            "yeterli disk alanı bulunduğundan emin olun veya 'Klasörü değiştir…' ile "
            "başka bir klasör seçin."
        ),
        "error_insufficient_files": "Birleştirmek için lütfen en az 2 PDF dosyası ekleyin.",
        "error_empty_page_range": "Lütfen en az bir sayfa veya aralık girin (ör. 1-3, 5).",
        "error_invalid_page_range": (
            "Geçersiz sayfa aralığı. Sayfa numaralarını ve biçimi kontrol edin (ör. 1-3, 5)."
        ),
        "error_invalid_page_range_with_max": (
            "Geçersiz sayfa aralığı. 1 ile {max_page} arasında sayfa girin (ör. 1-3, 5)."
        ),
        "error_invalid_page_edit": (
            "Geçersiz sayfa seçimi veya döndürme açısı. Belgede en az bir sayfa kalmalıdır."
        ),
        "error_invalid_target_size": (
            "Geçersiz hedef boyut. Lütfen sıfırdan büyük bir hedef boyut girin."
        ),
        "error_invalid_image": "Desteklenmeyen veya bozuk görsel dosyası: {name}",
        "error_invalid_password": "Geçersiz veya boş parola: {name}",
        "error_invalid_watermark": "Geçersiz filigran veya sayfa numarası ayarları.",
        "error_cannot_delete_all_pages": (
            "Tüm sayfalar silinemez; belgede en az 1 sayfa kalmalıdır."
        ),
        "error_unexpected": "Dosya okunurken beklenmeyen bir hata oluştu: {name}",
        "error_unexpected_general": "Beklenmeyen bir hata oluştu.",
        "error_details_title": "Hata ayrıntısı",
        "copy_error_button": "Panoya kopyala",
        "copied_error_button": "Kopyalandı",
        "merge_drop_hint": "PDF dosyalarını buraya sürükleyip bırakın",
        "merge_add_button": "PDF ekle…",
        "merge_file_dialog_title": "Birleştirilecek PDF dosyalarını seçin",
        "merge_files_group_title": "Birleştirilecek Dosyalar",
        "merge_list_empty": "Birleştirmek için en az 2 PDF dosyası ekleyin.",
        "merge_list_summary": "{files} dosya · Toplam {pages} sayfa",
        "merge_item_label": "{index}. {name} — {pages} sayfa · {size}",
        "merge_added_status": "{count} PDF dosyası eklendi.",
        "merge_partial_rejected": (
            "{added} dosya eklendi; {rejected} dosya atlandı ({last_error})"
        ),
        "move_up_button": "Yukarı Taşı",
        "move_down_button": "Aşağı Taşı",
        "remove_selected_button": "Seçileni Kaldır",
        "clear_list_button": "Listeyi Temizle",
        "merge_output_placeholder": "PDF eklendiğinde çıktı yolu burada gösterilir",
        "merge_button": "Birleştir",
        "status_merging": "Birleştiriliyor… ({done}/{total})",
        "merge_result_summary": "{files} dosya birleştirildi · Toplam {pages} sayfa ({size})",
        "split_mode_group_title": "Bölme Modu",
        "split_mode_ranges_label": "Sayfa aralıkları (her aralık ayrı bir PDF olur)",
        "split_ranges_placeholder": "ör. 1-3, 5, 8-10",
        "split_mode_every_page_label": "Her sayfayı ayrı PDF yap",
        "split_mode_every_n_label": "Her N sayfada bir böl:",
        "split_every_n_suffix": " sayfa",
        "split_output_folder_label": "Klasör: {path}",
        "split_output_placeholder": "PDF seçildiğinde çıktı klasörü burada gösterilir",
        "split_output_preview": "{count} PDF dosyası oluşturulacak (ör. {example})",
        "split_button": "Böl",
        "status_splitting": "Bölünüyor… ({done}/{total})",
        "split_result_summary": "{count} PDF dosyası oluşturuldu (toplam {size})",
        "split_result_folder": "Çıktı klasörü: {path}",
        "split_files_title": "Oluşturulan dosyalar",
        "pages_group_title": "Sayfalar",
        "pages_empty_hint": (
            "Sayfaları önizlemek, döndürmek, sıralamak veya silmek için bir PDF seçin."
        ),
        "pages_live_summary": (
            "Kalan: {kept}/{total} sayfa · Silinen: {removed} · Döndürülen: {rotated} · {order}"
        ),
        "pages_order_original": "Orijinal sıra",
        "pages_order_changed": "Sıra değiştirildi",
        "pages_preview_loading": "Önizlemeler hazırlanıyor… ({done}/{total})",
        "pages_preview_unavailable": (
            "Sayfa önizlemesi kullanılamıyor; numaralı kartlar gösteriliyor."
        ),
        "pages_card_label": "Sayfa {page}",
        "pages_card_rotated_label": "Sayfa {page} ({degrees}°)",
        "rotate_left_button": "Sola Döndür (-90°)",
        "rotate_right_button": "Sağa Döndür (+90°)",
        "move_earlier_button": "Öne Taşı",
        "move_later_button": "Arkaya Taşı",
        "delete_pages_button": "Sil",
        "reset_pages_button": "Sıfırla",
        "save_pages_button": "Kaydet",
        "status_saving_pages": "Sayfalar kaydediliyor… ({done}/{total})",
        "pages_result_summary": (
            "{pages} sayfa kaydedildi ({size}) · Silinen: {removed} · "
            "Döndürülen: {rotated} · {order}"
        ),
        "convert_mode_group_title": "Dönüştürme Modu",
        "convert_mode_images_to_pdf": "Görseller → PDF",
        "convert_mode_pdf_to_images": "PDF → Görseller",
        "convert_images_drop_hint": "Görsel dosyalarını buraya sürükleyip bırakın",
        "convert_images_add_button": "Görsel ekle…",
        "convert_images_dialog_title": "Görsel dosyalarını seçin",
        "convert_images_dialog_filter": (
            "Görsel dosyaları (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff)"
        ),
        "convert_images_group_title": "Dönüştürülecek Görseller",
        "convert_images_list_empty": (
            "Bir veya daha fazla görsel ekleyin (JPG, PNG, WebP, BMP, TIFF)."
        ),
        "convert_images_list_summary": "{count} görsel kuyrukta · Toplam {size}",
        "convert_image_item_label": "{index}. {name} · {size}",
        "convert_images_added_status": "{count} görsel eklendi.",
        "convert_images_partial_rejected": (
            "{added} görsel eklendi; {rejected} öğe atlandı ({last_error})"
        ),
        "convert_page_size_label": "Sayfa boyutu:",
        "convert_page_size_fit": "Görsele sığdır",
        "convert_page_size_a4": "A4",
        "convert_page_size_letter": "Letter",
        "convert_images_output_placeholder": "Görsel eklendiğinde çıktı yolu burada gösterilir",
        "convert_create_pdf_button": "PDF Oluştur",
        "status_creating_pdf": "PDF oluşturuluyor… ({done}/{total})",
        "convert_images_result_summary": "{pages} sayfalık PDF oluşturuldu ({size})",
        "convert_pdf_options_group_title": "Dışa Aktarma Ayarları",
        "convert_format_label": "Biçim:",
        "convert_format_png": "PNG",
        "convert_format_jpeg": "JPEG",
        "convert_dpi_label": "DPI:",
        "convert_ranges_label": "Sayfa aralığı (isteğe bağlı):",
        "convert_ranges_placeholder": "Boş = tüm sayfalar (ör. 1-3, 5)",
        "convert_export_preview": "{count} {fmt} dosyası oluşturulacak (ör. {example})",
        "convert_export_images_button": "Görselleri Dışa Aktar",
        "status_exporting_images": "Görseller aktarılıyor… ({done}/{total})",
        "convert_pdf_result_summary": "{count} görsel dosyası oluşturuldu (toplam {size})",
        "convert_exported_files_title": "Oluşturulan dosyalar",
        "security_mode_group_title": "Güvenlik ve Metadata Modu",
        "security_mode_protect": "Şifre Ekle",
        "security_mode_unlock": "Şifre Kaldır",
        "security_mode_metadata": "Metadata Temizle",
        "security_mode_flatten": "Düzleştir",
        "security_encrypted_file_summary": "{name} — Parola korumalı · {size}",
        "security_user_password_label": "Kullanıcı parolası (açılış):",
        "security_user_password_placeholder": "PDF açılırken istenecek parola",
        "security_owner_password_label": "Sahip parolası (isteğe bağlı):",
        "security_owner_password_placeholder": "İzin yönetimi için isteğe bağlı parola",
        "security_source_password_label": "Mevcut parola:",
        "security_source_password_placeholder": "Kilitli PDF'i yeniden şifrelemek için",
        "security_show_passwords": "Parolaları göster",
        "security_permissions_label": "İzinler:",
        "security_perm_print": "Yazdırmaya izin ver",
        "security_perm_copy": "Metin/görsel kopyalamaya izin ver",
        "security_perm_modify": "Belge düzenlemeye izin ver",
        "security_protect_button": "Şifrele",
        "status_protecting": "PDF şifreleniyor…",
        "security_protect_result_summary": "PDF AES-256 ile şifrelendi ({size})",
        "security_unlock_password_label": "Parola:",
        "security_unlock_password_placeholder": "PDF parolasını girin",
        "security_unlock_unencrypted_hint": ("Bu PDF parola korumalı değil; kilit açma atlanacak."),
        "security_unlock_button": "Şifreyi Kaldır",
        "status_unlocking": "Şifre kaldırılıyor…",
        "security_unlock_result_summary": "PDF şifresi kaldırıldı ({size})",
        "security_unlock_skipped": "Bu PDF şifreli değil; yeni dosya oluşturulmadı.",
        "security_metadata_password_label": "Parola (kilitli PDF için):",
        "security_read_metadata_button": "Metadata Oku",
        "security_metadata_empty": "DocInfo veya XMP metadata bulunamadı.",
        "security_metadata_locked_hint": (
            "PDF parola korumalı. Parolayı girip 'Metadata Oku' düğmesine tıklayın."
        ),
        "security_metadata_xmp_present": "Mevcut (temizlenecek)",
        "security_metadata_xmp_absent": "Yok",
        "security_clean_metadata_button": "Metadata Temizle",
        "status_cleaning_metadata": "Metadata temizleniyor…",
        "security_clean_result_summary": (
            "Metadata temizlendi ({size}) · Silinen alan: {removed} · XMP silindi: {xmp}"
        ),
        "security_flatten_forms_cb": "Form alanlarını düzleştir",
        "security_flatten_annotations_cb": "Açıklamaları düzleştir (bağlantılar korunur)",
        "security_flatten_select_one_hint": "Düzleştirmek için en az bir seçenek işaretleyin.",
        "security_flatten_password_label": "Parola (kilitli PDF için):",
        "security_flatten_button": "PDF'i Düzleştir",
        "status_flattening": "PDF düzleştiriliyor…",
        "security_flatten_result_summary": (
            "{pages} sayfa düzleştirildi ({size}) · Formlar: {forms} · Açıklamalar: {annotations}"
        ),
        "security_flatten_skipped": (
            "Düzleştirilecek form alanı veya açıklama bulunamadı; yeni dosya oluşturulmadı."
        ),
        "security_yes": "Evet",
        "security_no": "Hayır",
        "meta_title": "Başlık",
        "meta_author": "Yazar",
        "meta_subject": "Konu",
        "meta_keywords": "Anahtar Kelimeler",
        "meta_creator": "Oluşturucu",
        "meta_producer": "Üretici",
        "meta_creation_date": "Oluşturulma Tarihi",
        "meta_mod_date": "Değiştirilme Tarihi",
        "meta_xmp": "XMP Metadata",
        "watermark_mode_group_title": "Filigran ve Sayfa Numarası",
        "watermark_mode_text": "Metin Filigranı",
        "watermark_mode_image": "Görsel Filigranı",
        "watermark_mode_page_numbers": "Sayfa Numarası",
        "watermark_text_label": "Metin:",
        "watermark_text_placeholder": "GİZLİ",
        "watermark_position_label": "Konum:",
        "watermark_font_size_label": "Yazı boyutu:",
        "watermark_opacity_label": "Opaklık:",
        "watermark_angle_label": "Açı:",
        "watermark_color_label": "Renk:",
        "watermark_image_label": "Görsel:",
        "watermark_choose_image_button": "Görsel seç…",
        "watermark_image_dialog_title": "Filigran görseli seçin",
        "watermark_image_dialog_filter": (
            "Görsel dosyaları (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff)"
        ),
        "watermark_no_image_selected": "Görsel seçilmedi",
        "watermark_scale_label": "Ölçek:",
        "watermark_format_label": "Biçim:",
        "watermark_start_number_label": "Başlangıç no:",
        "watermark_margin_label": "Kenar boşluğu:",
        "watermark_page_ranges_label": "Sayfa aralığı (isteğe bağlı):",
        "watermark_page_ranges_placeholder": "Tüm sayfalar (ör. 1-3, 5)",
        "pos_center": "Orta",
        "pos_top_left": "Sol Üst",
        "pos_top_center": "Üst Orta",
        "pos_top_right": "Sağ Üst",
        "pos_bottom_left": "Sol Alt",
        "pos_bottom_center": "Alt Orta",
        "pos_bottom_right": "Sağ Alt",
        "page_num_fmt_number_only": "1, 2, 3",
        "page_num_fmt_page_of_total": "1 / 10",
        "page_num_fmt_dashed": "- 1 -",
        "color_gray": "Gri",
        "color_black": "Siyah",
        "color_red": "Kırmızı",
        "color_blue": "Mavi",
        "color_green": "Yeşil",
        "watermark_empty_text_error": "Lütfen bir filigran metni girin.",
        "watermark_no_image_error": "Lütfen geçerli bir filigran görseli seçin.",
        "watermark_run_text_button": "Metin Filigranı Ekle",
        "watermark_run_image_button": "Görsel Filigranı Ekle",
        "watermark_run_numbers_button": "Sayfa Numarası Ekle",
        "watermark_working_text": "Metin filigranı ekleniyor… ({done}/{total})",
        "watermark_working_image": "Görsel filigranı ekleniyor… ({done}/{total})",
        "watermark_working_numbers": "Sayfa numarası ekleniyor… ({done}/{total})",
        "watermark_result_text": "Metin filigranı {modified}/{total} sayfaya eklendi ({size})",
        "watermark_result_image": "Görsel filigranı {modified}/{total} sayfaya eklendi ({size})",
        "watermark_result_numbers": "{numbered}/{total} sayfa numaralandırıldı ({size})",
    },
}

_current_language = DEFAULT_LANGUAGE


def set_language(language_code: str) -> None:
    """Select the UI language. Unknown codes fall back to English.

    Args:
        language_code: Language code such as ``"tr"``, ``"en"`` or ``"tr_TR"``.
    """
    global _current_language
    short_code = language_code.split("_")[0].split("-")[0].lower()
    _current_language = short_code if short_code in _STRINGS else DEFAULT_LANGUAGE


def get_language() -> str:
    """Return the currently active two-letter language code."""
    return _current_language


def get(key: str, **kwargs: object) -> str:
    """Return the localized text for ``key``, formatted with ``kwargs``.

    Falls back to English if the key is missing in the current language.
    """
    table = _STRINGS[_current_language]
    value = table.get(key)
    if value is None:
        value = _STRINGS[DEFAULT_LANGUAGE][key]
    return value.format(**kwargs) if kwargs else value


def format_reason(reason_code: str) -> str:
    """Return a user-friendly localized explanation for a skip/unchanged reason code."""
    key = f"reason_{reason_code}"
    if key in _STRINGS[DEFAULT_LANGUAGE]:
        return get(key)
    return get("reason_unknown", code=reason_code)
