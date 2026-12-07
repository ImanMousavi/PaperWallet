from __future__ import annotations

import base64
import re
import secrets
import string
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

import cairosvg
from eth_account import Account
from qrcode.main import QRCode


# A5 landscape, in PDF points (1 point = 1/72 inch).
A5_WIDTH_PT = 595.276
A5_HEIGHT_PT = 419.528

TEMPLATE_PATH = Path("template.svg")
OUTPUT_DIR = Path(".")


def generate_security_suffix(length: int = 32) -> str:
    """Generate a high-entropy BIP39 passphrase."""
    if length < 16:
        raise ValueError("Passphrase length must be at least 16 characters.")

    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def text_to_qr_base64(text: str) -> str:
    """Encode text as a PNG QR code and return its Base64 representation."""
    qr = QRCode(box_size=8, border=2)
    qr.add_data(text)
    qr.make(fit=True)

    image = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def safe_filename(value: str, fallback: str = "wallet") -> str:
    """Create a filesystem-safe filename from a user-provided note."""
    filename = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip().lower())
    filename = filename.strip("_-")
    return filename or fallback


def format_address_lines(address: str) -> tuple[str, str]:
    """Split a checksum address into two short lines of 4-character groups."""
    body = address.removeprefix("0x")
    groups = [body[index:index + 4] for index in range(0, len(body), 4)]
    if groups:
        groups[0] = f"0x{groups[0]}"
    return " ".join(groups[:5]), " ".join(groups[5:10])


def format_passphrase_lines(passphrase: str) -> tuple[str, str]:
    """Split a passphrase into two lines of 4-character groups."""
    if not passphrase:
        return "", ""

    groups = [
        passphrase[index:index + 4]
        for index in range(0, len(passphrase), 4)
    ]
    return " ".join(groups[:4]), " ".join(groups[4:8])


def build_replacements(
    note: str,
    address: str,
    private_key: str,
    mnemonic: str,
    qr_base64: str,
    passphrase: str,
) -> dict[str, str]:
    words = mnemonic.split()
    if len(words) != 24:
        raise ValueError(
            f"Expected a 24-word mnemonic, received {len(words)} words."
        )

    address_line_1, address_line_2 = format_address_lines(address)
    passphrase_line_1, passphrase_line_2 = format_passphrase_lines(passphrase)
    replacements = {
        "##NOTE_BOX": note,
        "#ADDR1#": address_line_1,
        "#ADDR2#": address_line_2,
        "#PRIVATE_KEY#": private_key,
        "#qr_code_base64#": qr_base64,
        "#PASS1#": passphrase_line_1,
        "#PASS2#": passphrase_line_2,
    }
    replacements.update({
        f"#T{i}#": word for i, word in enumerate(words, start=1)
    })
    return replacements


def render_pdf(
    template_path: Path,
    output_path: Path,
    replacements: dict[str, str],
) -> None:
    """Render the SVG template directly to PDF without a temporary SVG file."""
    if not template_path.is_file():
        raise FileNotFoundError(f"SVG template not found: {template_path}")

    svg = template_path.read_text(encoding="utf-8")

    for marker, value in replacements.items():
        # Escape inserted values so user input cannot break SVG/XML markup.
        svg = svg.replace(
            marker,
            escape(value, {'"': "&quot;", "'": "&apos;"}),
        )

    pdf_bytes = cairosvg.svg2pdf(
        bytestring=svg.encode("utf-8"),
        output_width=A5_WIDTH_PT,
        output_height=A5_HEIGHT_PT,
    )

    output_path.write_bytes(pdf_bytes)

    # Wallet backup PDFs contain highly sensitive recovery information.
    try:
        output_path.chmod(0o600)
    except OSError:
        pass


def main(note: str, use_passphrase: bool) -> None:
    note = note.strip()
    if not note:
        raise ValueError("The note cannot be empty.")

    Account.enable_unaudited_hdwallet_features()

    passphrase = generate_security_suffix() if use_passphrase else ""

    account, mnemonic = Account.create_with_mnemonic(
        passphrase=passphrase,
        num_words=24,
    )

    # Keep the private key in memory and include it in the generated backup.
    private_key = account.key.hex()

    qr_base64 = text_to_qr_base64(mnemonic)
    replacements = build_replacements(
        note=note,
        address=account.address,
        private_key=private_key,
        mnemonic=mnemonic,
        qr_base64=qr_base64,
        passphrase=passphrase,
    )

    filename = safe_filename(note)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    full_backup = OUTPUT_DIR / f"{filename}.pdf"
    render_pdf(TEMPLATE_PATH, full_backup, replacements)

    # This backup omits the BIP39 passphrase and cannot restore the same
    # wallet when a non-empty passphrase was used.
    mnemonic_only_backup = OUTPUT_DIR / f"{filename}_mnemonic_only.pdf"
    mnemonic_only_replacements = {
        **replacements,
        "#PASS1#": "",
        "#PASS2#": "",
    }
    render_pdf(TEMPLATE_PATH, mnemonic_only_backup, mnemonic_only_replacements)

    print(f"Wallet address: {account.address}")
    print(f"Private key: {private_key}")
    print(f"Full backup PDF: {full_backup}")
    print(f"Mnemonic-only PDF: {mnemonic_only_backup}")

    if use_passphrase:
        print(
            "IMPORTANT: The mnemonic-only PDF cannot restore this same wallet "
            "without the BIP39 passphrase."
        )

    print(
        "SECURITY WARNING: The private key and recovery phrase grant full "
        "control of the wallet. Do not share them or leave them in terminal "
        "history, logs, screenshots, cloud storage, or unencrypted backups."
    )


if __name__ == "__main__":
    note = input("Enter the note: ").strip()
    passphrase_input = input("Use BIP39 passphrase? (Y/n): ").strip().lower()
    use_passphrase = passphrase_input in ("", "y", "yes")

    try:
        main(note, use_passphrase)
    except (ValueError, FileNotFoundError) as exc:
        raise SystemExit(f"Error: {exc}") from exc
