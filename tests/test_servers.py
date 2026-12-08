import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from servers import Server, parse_servers  # noqa: E402


class ParseServersTest(unittest.TestCase):
    def test_single_server_keeps_the_original_env_format(self):
        env = 'API_KEY="abc"\nBASE_URL="https://cam.example.com"\n'

        self.assertEqual(
            parse_servers(env),
            [Server("cam.example.com", "https://cam.example.com", "abc")],
        )

    def test_numbered_entries_are_ordered_by_number_not_file_order(self):
        env = (
            "BASE_URL_3=https://third.example\nAPI_KEY_3=k3\n"
            "BASE_URL=https://first.example\nAPI_KEY=k1\n"
            "BASE_URL_2=https://second.example\nAPI_KEY_2=k2\n"
        )

        urls = [s.base_url for s in parse_servers(env)]

        self.assertEqual(
            urls,
            ["https://first.example", "https://second.example", "https://third.example"],
        )

    def test_name_is_used_when_given(self):
        env = "NAME=MIT\nBASE_URL=https://a.example\nAPI_KEY=k\n"

        self.assertEqual(parse_servers(env)[0].name, "MIT")

    def test_trailing_slash_is_removed_from_the_url(self):
        env = "BASE_URL=https://a.example/\nAPI_KEY=k\n"

        self.assertEqual(parse_servers(env)[0].base_url, "https://a.example")

    def test_entries_without_a_key_are_skipped(self):
        env = "BASE_URL=https://a.example\nAPI_KEY=k\nBASE_URL_2=https://b.example\n"

        self.assertEqual([s.base_url for s in parse_servers(env)], ["https://a.example"])

    def test_missing_url_falls_back_to_localhost_like_before(self):
        self.assertEqual(parse_servers("API_KEY=k\n")[0].base_url, "http://localhost:3000")

    def test_comments_blank_lines_and_single_quotes_are_handled(self):
        env = "# comment\n\nAPI_KEY='k'\nBASE_URL = 'https://a.example'\n"

        self.assertEqual(parse_servers(env), [Server("a.example", "https://a.example", "k")])

    def test_empty_file_gives_no_servers(self):
        self.assertEqual(parse_servers(""), [])


if __name__ == "__main__":
    unittest.main()
