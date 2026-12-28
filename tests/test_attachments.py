"""Files on tickets: what is accepted, who can download, how they show."""

import io
import zipfile

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from PIL import Image
from rest_framework.test import APIClient

from apps.tickets import services
from apps.tickets.attachments import check_upload, check_uploads, clean_name
from apps.tickets.errors import InvalidData
from apps.tickets.models import Attachment
from apps.tickets.services import Target

# --- Sample files -----------------------------------------------------------


def png(name="photo caisse.png"):
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


def jpg(name="vitrine.JPG"):
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buffer, "JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


def pdf(name="facture.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n", "application/pdf")


def docx(name="contrat.docx"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", "<w:document/>")
    return SimpleUploadedFile(name, buffer.getvalue())


def csv(name="stock.csv"):
    return SimpleUploadedFile(name, "code;taille;qté\nS216784;40;3\n".encode())


# --- What is accepted -------------------------------------------------------


@pytest.mark.parametrize(
    "upload, content_type, inline",
    [
        (png(), "image/png", True),
        (jpg(), "image/jpeg", True),
        (pdf(), "application/pdf", False),
        (docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", False),
        (csv(), "text/csv", False),
    ],
)
def test_accepted_files(upload, content_type, inline):
    name, found_type, found_inline = check_upload(upload)
    assert found_type == content_type and found_inline is inline
    assert upload.read(4)  # the file can still be read after the check


@pytest.mark.parametrize(
    "upload",
    [
        SimpleUploadedFile("virus.exe", b"MZ\x90\x00"),
        SimpleUploadedFile("photo.png", b"MZ\x90\x00 renamed program"),
        SimpleUploadedFile("photo.png", b"<html><script>alert(1)</script></html>"),
        SimpleUploadedFile("page.html", b"<html></html>"),
        SimpleUploadedFile("dessin.svg", b"<svg onload=alert(1)>"),
        SimpleUploadedFile("vide.pdf", b""),
        SimpleUploadedFile("binaire.txt", b"abc\x00def"),
    ],
)
def test_refused_files(upload):
    with pytest.raises(InvalidData):
        check_upload(upload)


def test_size_and_count_limits(settings):
    settings.MAX_UPLOAD_MB = 1
    big = SimpleUploadedFile("big.pdf", b"%PDF-" + b"0" * (1024 * 1024))
    with pytest.raises(InvalidData) as error:
        check_upload(big)
    assert "1 Mo" in error.value.message or "1 MB" in error.value.message
    settings.MAX_FILES_PER_UPLOAD = 2
    with pytest.raises(InvalidData):
        check_uploads([pdf(), pdf(), pdf()])


def test_file_names_are_cleaned():
    assert clean_name("C:\\fakepath\\Photo caisse (1).JPG") == "Photo caisse (1).jpg"
    assert clean_name("../../etc/passwd.txt") == "passwd.txt"
    assert clean_name('<script>"x".pdf') == "scriptx.pdf"
    assert clean_name("صورة المحل.png") == "صورة المحل.png"
    assert clean_name("<>.pdf") == "file.pdf"
    with pytest.raises(InvalidData):  # ".pdf" alone has no extension: refused
        check_upload(SimpleUploadedFile(".pdf", b"%PDF-1.4"))


# --- Services ---------------------------------------------------------------


def test_files_with_a_new_ticket(org):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="Caisse",
        targets=[Target(team=org.it)],
        files=[png(), pdf()],
    )
    files = list(ticket.attachments.all())
    assert [f.name for f in files] == ["photo caisse.png", "facture.pdf"]
    assert all(f.comment is None and not f.is_internal for f in files)
    assert files[0].file.name.startswith("tickets/") and "caisse" not in files[0].file.name
    assert ticket.events.get(type="ticket.created").payload["files"] == 2


def test_bad_file_refuses_the_whole_ticket(org):
    with pytest.raises(InvalidData):
        services.create_ticket(
            actor=org.store_boss,
            requested_by="Lina Benali",
            title="x",
            targets=[Target(team=org.it)],
            files=[png(), SimpleUploadedFile("x.exe", b"MZ")],
        )
    assert not Attachment.objects.exists()


def test_comment_can_be_only_files(org):
    ticket = services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="x", targets=[Target(team=org.it)]
    )
    comment = services.add_comment(org.store_boss, ticket, "", files=[jpg()])
    assert comment.attachments.count() == 1
    with pytest.raises(InvalidData):
        services.add_comment(org.store_boss, ticket, "  ", files=[])


def test_internal_note_files_are_internal(org):
    ticket = services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="x", targets=[Target(team=org.it)]
    )
    services.add_comment(org.it_sami, ticket, "Devis", internal=True, files=[pdf()])
    assert ticket.attachments.get().is_internal


def test_deleting_a_ticket_deletes_its_files(org, django_capture_on_commit_callbacks):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="x",
        targets=[Target(team=org.it)],
        files=[pdf()],
    )
    stored = ticket.attachments.get().file
    assert stored.storage.exists(stored.name)
    with django_capture_on_commit_callbacks(execute=True):
        ticket.delete()
    assert not stored.storage.exists(stored.name)


# --- Web app ----------------------------------------------------------------


@pytest.fixture
def ticket_with_files(org):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="Caisse",
        targets=[Target(team=org.it)],
        files=[png()],
    )
    services.add_comment(org.store_boss, ticket, "La facture", files=[pdf()])
    services.add_comment(org.it_sami, ticket, "Devis interne", internal=True, files=[docx()])
    return ticket


def login(user):
    client = Client()
    client.force_login(user)
    return client


def test_upload_from_the_new_ticket_page(org):
    response = login(org.store_boss).post(
        "/tickets/new/",
        {
            "requested_by": "Lina",
            "type": "general",
            "title": "Vitrine",
            "targets": ["team:IT"],
            "files": [jpg(), pdf()],
        },
    )
    assert response.status_code == 302
    ticket = org.store_boss.created_tickets.get(title="Vitrine")
    assert ticket.attachments.count() == 2


def test_upload_with_a_comment(org, ticket_with_files):
    response = login(org.it_sami).post(
        f"/tickets/{ticket_with_files.public_id}/comment/",
        {"body": "", "files": [jpg()]},
        follow=True,
    )
    assert "Commentaire ajouté." in response.content.decode()
    assert ticket_with_files.attachments.count() == 4


def test_refused_upload_shows_why(org, ticket_with_files):
    response = login(org.it_sami).post(
        f"/tickets/{ticket_with_files.public_id}/comment/",
        {"body": "voici", "files": [SimpleUploadedFile("x.exe", b"MZ")]},
        follow=True,
    )
    assert "x.exe : ce type de fichier n" in response.content.decode()
    assert ticket_with_files.attachments.count() == 3


def test_ticket_page_shows_files(org, ticket_with_files):
    html = login(org.it_sami).get(f"/tickets/{ticket_with_files.public_id}/").content.decode()
    picture = ticket_with_files.attachments.get(name="photo caisse.png")
    assert f"/files/{picture.pk}/?inline=1" in html  # thumbnail
    assert "facture.pdf" in html and "contrat.docx" in html
    assert "3 fichiers" in html


def test_requester_never_sees_internal_files(org, ticket_with_files):
    internal = ticket_with_files.attachments.get(is_internal=True)
    store = login(org.store_boss)
    html = store.get(f"/tickets/{ticket_with_files.public_id}/").content.decode()
    assert "contrat.docx" not in html and "2 fichiers" in html
    assert store.get(f"/files/{internal.pk}/").status_code == 404
    assert login(org.it_sami).get(f"/files/{internal.pk}/").status_code == 200


def test_download_headers(org, ticket_with_files):
    picture = ticket_with_files.attachments.get(name="photo caisse.png")
    document = ticket_with_files.attachments.get(name="facture.pdf")
    it = login(org.it_sami)

    response = it.get(f"/files/{document.pk}/")
    assert response.status_code == 200
    assert response["Content-Disposition"].startswith("attachment;")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert b"".join(response.streaming_content).startswith(b"%PDF")

    assert it.get(f"/files/{picture.pk}/?inline=1")["Content-Disposition"].startswith("inline;")
    # only pictures may be shown in the page, never a PDF
    assert it.get(f"/files/{document.pk}/?inline=1")["Content-Disposition"].startswith(
        "attachment;"
    )


def test_outsiders_cannot_download(org, ticket_with_files):
    picture = ticket_with_files.attachments.first()
    assert login(org.hr_ana).get(f"/files/{picture.pk}/").status_code == 404
    assert Client().get(f"/files/{picture.pk}/").status_code == 302  # login first
    assert login(org.it_sami).get("/files/99999/").status_code == 404


def test_missing_file_on_disk_is_404(org, ticket_with_files):
    picture = ticket_with_files.attachments.first()
    picture.file.storage.delete(picture.file.name)
    assert login(org.it_sami).get(f"/files/{picture.pk}/").status_code == 404


# --- API --------------------------------------------------------------------


def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def test_api_upload_list_and_download(org, ticket_with_files):
    url = f"/api/v1/tickets/{ticket_with_files.public_id}"
    created = api(org.it_sami).post(
        f"{url}/comments/", {"body": "Photo", "files": [jpg()]}, format="multipart"
    )
    assert created.status_code == 201
    assert created.data["attachments"][0]["name"] == "vitrine.jpg"

    handler_files = api(org.it_sami).get(f"{url}/attachments/").data
    assert len(handler_files) == 4
    requester_files = api(org.store_boss).get(f"{url}/attachments/").data
    assert {f["name"] for f in requester_files} == {
        "photo caisse.png",
        "facture.pdf",
        "vitrine.jpg",
    }

    download = api(org.store_boss).get(requester_files[0]["download"])
    assert download.status_code == 200
    internal = ticket_with_files.attachments.get(is_internal=True)
    assert api(org.store_boss).get(f"{url}/attachments/{internal.pk}/").status_code == 404


def test_api_file_of_another_ticket_is_404(org, ticket_with_files):
    other = services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="y", targets=[Target(team=org.it)]
    )
    picture = ticket_with_files.attachments.first()
    response = api(org.it_sami).get(f"/api/v1/tickets/{other.public_id}/attachments/{picture.pk}/")
    assert response.status_code == 404


def test_api_refuses_bad_files(org, ticket_with_files):
    response = api(org.it_sami).post(
        f"/api/v1/tickets/{ticket_with_files.public_id}/comments/",
        {"files": [SimpleUploadedFile("x.png", b"<html>")]},
        format="multipart",
    )
    assert response.status_code == 400
    assert response.data["error"]["code"] == "invalid_data"
