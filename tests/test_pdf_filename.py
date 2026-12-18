from unittest import TestCase
from unittest.mock import patch
from urllib.parse import unquote

from app.services.storage import pdf_filename, signed


class PdfFilenameTests(TestCase):
    def test_portable_filename(self):
        self.assertEqual(pdf_filename(" 旅行英语.PDF "), "旅行英语.pdf")
        self.assertEqual(pdf_filename('../酒店:入住/点餐?\r\n'), "酒店 入住 点餐.pdf")
        self.assertEqual(pdf_filename("  "), "教材.pdf")
        self.assertEqual(pdf_filename("CON"), "_CON.pdf")
        self.assertEqual(pdf_filename("英" * 100), "英" * 66 + ".pdf")

    @patch("app.services.storage.client")
    def test_only_download_sets_filename(self, client):
        sign = client.return_value.generate_presigned_url
        signed("book.pdf")
        self.assertNotIn("ResponseContentDisposition", sign.call_args.kwargs["Params"])
        signed("book.pdf", pdf_title="英语 100% & A+B")
        params = sign.call_args.kwargs["Params"]
        self.assertEqual(params["Key"], "book.pdf")
        header = params["ResponseContentDisposition"]
        self.assertTrue(header.isascii())
        self.assertEqual(unquote(header.split("filename*=UTF-8''")[1]), "英语 100% & A+B.pdf")
