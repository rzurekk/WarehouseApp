from flask import Response, current_app
from app.services.exports import export_to_csv, export_to_xlsx


def get_db_session():
    return current_app.extensions["warehouse_db"].session


def make_csv_response(filename: str, headers: list[str], rows: list[list]) -> Response:
    payload = export_to_csv(headers, rows)
    return Response(
        payload,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def make_xlsx_response(
    filename: str,
    sheet_title: str,
    headers: list[str],
    rows: list[list],
    summary_row: list | None = None,
) -> Response:
    payload = export_to_xlsx(sheet_title, headers, rows, summary_row=summary_row)
    return Response(
        payload,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def make_pdf_response(filename: str, payload: bytes, inline: bool = False) -> Response:
    disposition = "inline" if inline else "attachment"
    return Response(
        payload,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )
