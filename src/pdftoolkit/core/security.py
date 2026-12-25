"""Pure-Python PDF security (AES-256 encrypt/decrypt) and metadata inspection/cleaning."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pikepdf

from pdftoolkit.core._io import (
    create_temp_file,
    detect_pdfa_part,
    file_size,
    has_digital_signature,
    move_temp_into_place,
    paths_refer_to_same_file,
    remove_file,
    save_pdf_to_temp,
)
from pdftoolkit.core.errors import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    InvalidPasswordError,
    PdfAccessError,
    PdfNotFoundError,
    PdfWriteError,
)
from pdftoolkit.core.paths import (
    default_cleaned_output_path,
    default_protected_output_path,
    default_unlocked_output_path,
    has_reserved_windows_component,
)

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]

_STANDARD_INFO_KEYS = (
    "/Title",
    "/Author",
    "/Subject",
    "/Keywords",
    "/Creator",
    "/Producer",
    "/CreationDate",
    "/ModDate",
)


@dataclass(frozen=True, slots=True)
class EncryptionPermissions:
    """Document permission flags applied when encrypting a PDF."""

    allow_print: bool = True
    allow_copy: bool = True
    allow_modify: bool = False


@dataclass(frozen=True, slots=True)
class SecurityResult:
    """Summary returned by ``encrypt_pdf`` and ``decrypt_pdf``."""

    source_path: Path
    output_path: Path | None
    output_size: int
    skipped: bool = False
    has_digital_signature: bool = False
    encryption_removed: bool = False
    is_pdfa: bool = False


@dataclass(frozen=True, slots=True)
class PdfMetadata:
    """Read-only snapshot of a PDF's DocInfo and XMP metadata."""

    title: str
    author: str
    subject: str
    keywords: str
    creator: str
    producer: str
    creation_date: str
    mod_date: str
    extra_fields: tuple[tuple[str, str], ...]
    has_xmp: bool
    total_fields: int


@dataclass(frozen=True, slots=True)
class MetadataCleanResult:
    """Summary returned by ``clean_pdf_metadata``."""

    source_path: Path
    output_path: Path
    removed_fields: int
    xmp_removed: bool
    output_size: int
    has_digital_signature: bool = False
    encryption_removed: bool = False
    is_pdfa: bool = False


def _check_cancelled(is_cancelled: CancelCheck | None, path: Path) -> None:
    if is_cancelled is not None and is_cancelled():
        raise CancelledError(path)


def _open_pdf_with_password(path: Path, password: str = "") -> pikepdf.Pdf:
    """Open ``path`` using ``password`` without ever logging the password value."""
    if not path.is_file():
        raise PdfNotFoundError(path)
    try:
        return pikepdf.open(path, password=password)
    except pikepdf.PasswordError as exc:
        if password == "":
            raise EncryptedPdfError(path) from exc
        raise InvalidPasswordError(path, "Incorrect password for PDF") from exc
    except pikepdf.PdfError as exc:
        raise CorruptedPdfError(path) from exc
    except FileNotFoundError as exc:
        raise PdfNotFoundError(path) from exc
    except OSError as exc:
        raise PdfAccessError(path) from exc


def _to_pikepdf_permissions(perms: EncryptionPermissions) -> pikepdf.Permissions:
    return pikepdf.Permissions(
        accessibility=True,
        extract=perms.allow_copy,
        modify_annotation=perms.allow_modify,
        modify_assembly=perms.allow_modify,
        modify_form=perms.allow_modify,
        modify_other=perms.allow_modify,
        print_highres=perms.allow_print,
        print_lowres=perms.allow_print,
    )


def _safe_str(value: object) -> str:
    if value is None:
        return ""
    try:
        return str(value).strip()
    except Exception:
        return ""


def _extract_metadata(pdf: pikepdf.Pdf) -> PdfMetadata:
    standard_values: dict[str, str] = {key: "" for key in _STANDARD_INFO_KEYS}
    extra_pairs: list[tuple[str, str]] = []

    if "/Info" in pdf.trailer:
        docinfo = pdf.docinfo
        for raw_key, raw_val in docinfo.items():
            key_str = str(raw_key)
            val_str = _safe_str(raw_val)
            if not val_str:
                continue
            if key_str in standard_values:
                standard_values[key_str] = val_str
            else:
                extra_pairs.append((key_str.lstrip("/"), val_str))

    extra_pairs.sort(key=lambda item: item[0].lower())
    has_xmp = isinstance(pdf.Root, pikepdf.Dictionary) and "/Metadata" in pdf.Root
    non_empty_standard = sum(1 for val in standard_values.values() if val)
    total_fields = non_empty_standard + len(extra_pairs) + (1 if has_xmp else 0)

    return PdfMetadata(
        title=standard_values["/Title"],
        author=standard_values["/Author"],
        subject=standard_values["/Subject"],
        keywords=standard_values["/Keywords"],
        creator=standard_values["/Creator"],
        producer=standard_values["/Producer"],
        creation_date=standard_values["/CreationDate"],
        mod_date=standard_values["/ModDate"],
        extra_fields=tuple(extra_pairs),
        has_xmp=has_xmp,
        total_fields=total_fields,
    )


def _resolve_non_overwriting_output(
    src_path: Path,
    output: Path | None,
    default_fn: Callable[[Path], Path],
) -> Path:
    desired = Path(output) if output is not None else default_fn(src_path)
    if paths_refer_to_same_file(src_path, desired):
        desired = default_fn(desired)
    if has_reserved_windows_component(desired) or not desired.parent.is_dir():
        raise PdfWriteError(desired)
    return desired


def encrypt_pdf(
    source: Path,
    *,
    user_password: str = "",
    owner_password: str = "",
    source_password: str = "",
    permissions: EncryptionPermissions | None = None,
    output: Path | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> SecurityResult:
    """Encrypt a PDF using AES-256 (``R=6``) and write a new copy.

    At least one of ``user_password`` or ``owner_password`` must be non-empty.
    When only ``user_password`` is given, ``owner_password`` is set equal to it.

    Raises:
        InvalidPasswordError: Both passwords are empty, or ``source_password`` is wrong.
        EncryptedPdfError: Source requires a user password and ``source_password`` is empty.
        PdfNotFoundError / PdfAccessError / CorruptedPdfError: Source PDF error.
        PdfWriteError: Output path cannot be written or uses a reserved Windows name.
        CancelledError: ``is_cancelled()`` returned ``True``.
    """
    src_path = Path(source)
    if not user_password and not owner_password:
        raise InvalidPasswordError(src_path, "At least one password must be provided")

    effective_owner = owner_password if owner_password else user_password
    effective_perms = permissions if permissions is not None else EncryptionPermissions()
    desired_output = _resolve_non_overwriting_output(
        src_path, output, default_protected_output_path
    )

    temp_path = create_temp_file(desired_output)
    committed = False

    try:
        _check_cancelled(is_cancelled, src_path)
        with _open_pdf_with_password(src_path, source_password) as pdf:
            _check_cancelled(is_cancelled, src_path)
            sig = has_digital_signature(pdf)
            pdfa_part = detect_pdfa_part(pdf)
            is_pdfa = pdfa_part is not None
            encryption = pikepdf.Encryption(
                user=user_password,
                owner=effective_owner,
                R=6,
                allow=_to_pikepdf_permissions(effective_perms),
            )
            object_stream_mode = (
                pikepdf.ObjectStreamMode.preserve
                if pdfa_part == 1
                else pikepdf.ObjectStreamMode.generate
            )
            try:
                pdf.save(
                    temp_path,
                    compress_streams=True,
                    object_stream_mode=object_stream_mode,
                    encryption=encryption,
                )
            except OSError as exc:
                raise PdfWriteError(desired_output) from exc

        final_path = move_temp_into_place(temp_path, desired_output)
        committed = True
        if progress is not None:
            progress(1, 1)
        return SecurityResult(
            source_path=src_path,
            output_path=final_path,
            output_size=file_size(final_path, report_as=final_path),
            skipped=False,
            has_digital_signature=sig,
            encryption_removed=False,
            is_pdfa=is_pdfa,
        )
    finally:
        if not committed:
            remove_file(temp_path)


def decrypt_pdf(
    source: Path,
    *,
    password: str = "",
    output: Path | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> SecurityResult:
    """Remove encryption from a PDF using ``password`` and write an unlocked copy.

    If the source PDF is not encrypted, returns ``skipped=True`` without writing
    any output file.

    Raises:
        InvalidPasswordError: Non-empty ``password`` does not match the PDF.
        EncryptedPdfError: PDF requires a password and ``password`` is empty.
        PdfNotFoundError / PdfAccessError / CorruptedPdfError: Source PDF error.
        PdfWriteError: Output path cannot be written or uses a reserved Windows name.
        CancelledError: ``is_cancelled()`` returned ``True``.
    """
    src_path = Path(source)
    _check_cancelled(is_cancelled, src_path)

    with _open_pdf_with_password(src_path, password) as pdf:
        sig = has_digital_signature(pdf)
        pdfa_part = detect_pdfa_part(pdf)
        is_pdfa = pdfa_part is not None

        if not pdf.is_encrypted:
            return SecurityResult(
                source_path=src_path,
                output_path=None,
                output_size=0,
                skipped=True,
                has_digital_signature=sig,
                encryption_removed=False,
                is_pdfa=is_pdfa,
            )

        desired_output = _resolve_non_overwriting_output(
            src_path, output, default_unlocked_output_path
        )
        temp_path = create_temp_file(desired_output)
        committed = False
        try:
            _check_cancelled(is_cancelled, src_path)
            object_stream_mode = (
                pikepdf.ObjectStreamMode.preserve
                if pdfa_part == 1
                else pikepdf.ObjectStreamMode.generate
            )
            try:
                pdf.save(
                    temp_path,
                    compress_streams=True,
                    object_stream_mode=object_stream_mode,
                    encryption=False,
                )
            except OSError as exc:
                raise PdfWriteError(desired_output) from exc
        except BaseException:
            remove_file(temp_path)
            raise

    try:
        final_path = move_temp_into_place(temp_path, desired_output)
        committed = True
    finally:
        if not committed:
            remove_file(temp_path)

    if progress is not None:
        progress(1, 1)
    return SecurityResult(
        source_path=src_path,
        output_path=final_path,
        output_size=file_size(final_path, report_as=final_path),
        skipped=False,
        has_digital_signature=sig,
        encryption_removed=True,
        is_pdfa=is_pdfa,
    )


def read_pdf_metadata(source: Path, *, password: str = "") -> PdfMetadata:
    """Read DocInfo and XMP metadata presence from ``source`` without modifying it."""
    src_path = Path(source)
    with _open_pdf_with_password(src_path, password) as pdf:
        return _extract_metadata(pdf)


def clean_pdf_metadata(
    source: Path,
    *,
    password: str = "",
    output: Path | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> MetadataCleanResult:
    """Strip DocInfo and XMP metadata from ``source`` and write a new cleaned PDF.

    Raises:
        InvalidPasswordError: Non-empty ``password`` does not match the PDF.
        EncryptedPdfError: PDF requires a password and ``password`` is empty.
        PdfNotFoundError / PdfAccessError / CorruptedPdfError: Source PDF error.
        PdfWriteError: Output path cannot be written or uses a reserved Windows name.
        CancelledError: ``is_cancelled()`` returned ``True``.
    """
    src_path = Path(source)
    desired_output = _resolve_non_overwriting_output(src_path, output, default_cleaned_output_path)

    temp_path = create_temp_file(desired_output)
    committed = False

    try:
        _check_cancelled(is_cancelled, src_path)
        with _open_pdf_with_password(src_path, password) as pdf:
            before = _extract_metadata(pdf)
            docinfo_removed = before.total_fields - (1 if before.has_xmp else 0)
            xmp_removed = before.has_xmp
            sig = has_digital_signature(pdf)
            was_encrypted = pdf.is_encrypted
            pdfa_part = detect_pdfa_part(pdf)
            is_pdfa = pdfa_part is not None

            if isinstance(pdf.Root, pikepdf.Dictionary) and "/Metadata" in pdf.Root:
                del pdf.Root["/Metadata"]

            if "/Info" in pdf.trailer:
                for key in list(pdf.docinfo.keys()):
                    del pdf.docinfo[key]
                del pdf.trailer["/Info"]

            _check_cancelled(is_cancelled, src_path)
            save_pdf_to_temp(
                pdf,
                temp_path,
                desired_output,
                preserve_object_streams=(pdfa_part == 1),
            )

        final_path = move_temp_into_place(temp_path, desired_output)
        committed = True
        if progress is not None:
            progress(1, 1)
        return MetadataCleanResult(
            source_path=src_path,
            output_path=final_path,
            removed_fields=docinfo_removed,
            xmp_removed=xmp_removed,
            output_size=file_size(final_path, report_as=final_path),
            has_digital_signature=sig,
            encryption_removed=was_encrypted,
            is_pdfa=is_pdfa,
        )
    finally:
        if not committed:
            remove_file(temp_path)
