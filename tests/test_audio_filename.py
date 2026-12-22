from unittest import TestCase
from unittest.mock import patch
from urllib.parse import quote

from app.services.storage import signed


class AudioFilenameTests(TestCase):
    @patch("app.services.storage.client")
    def test_audio_disposition_and_filename(self, client):
        sign = client.return_value.generate_presigned_url
        key = "audio/listenings/user/uuid.mp3"
        for title, expected, fallback in [
            ("Ordering Food at a Restaurant", "Ordering Food at a Restaurant.mp3", "Ordering Food at a Restaurant.mp3"),
            ('../点餐:"A+B" 100% & Tea?\r\n', "点餐 A+B 100% & Tea.mp3", "Listening.mp3"),
            ("Lesson.MP3.mp3", "Lesson.mp3", "Lesson.mp3"),
            ("", "Listening.mp3", "Listening.mp3"),
            (" /:*? ", "Listening.mp3", "Listening.mp3"),
            ("CON", "_CON.mp3", "_CON.mp3"),
            ("英" * 100, "英" * 66 + ".mp3", "Listening.mp3"),
        ]:
            # 两种用途仅改变处置方式，文件名清洗和编码规则保持一致。
            for download, disposition in [(False, "inline"), (True, "attachment")]:
                with self.subTest(title=title, download=download):
                    signed(key, audio_title=title, audio_download=download)
                    args = sign.call_args.kwargs
                    self.assertEqual(args["ExpiresIn"], 3600)
                    self.assertEqual(args["Params"]["Key"], key)
                    self.assertEqual(args["Params"]["ResponseContentDisposition"],
                                     f"""{disposition}; filename="{fallback}"; filename*=UTF-8''{quote(expected, safe="")}""")
