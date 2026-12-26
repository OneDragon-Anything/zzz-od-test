from one_dragon.base.push.curl_generator import CurlGenerator


class TestCurlGenerator:

    def test_unix_keeps_unreplaced_variables_literal(self):
        config = {
            'url': 'https://example.com/hook',
            'headers': '{"X-Time": "$timestamp"}',
            'body': '{"image": "$image"}',
        }

        command = CurlGenerator().generate_unix_curl(config)

        assert '-H "X-Time: \\$timestamp"' in command
        assert '-d "{\\"image\\":\\"\\$image\\"}"' in command

    def test_unix_header_escapes_backslash_before_dollar(self):
        config = {
            'url': 'https://example.com/hook',
            'headers': '{"X-A": "\\\\$(printf INJECTED)"}',
        }

        command = CurlGenerator().generate_unix_curl(config)

        assert '-H "X-A: \\\\\\$(printf INJECTED)"' in command

    def test_pwsh_header_keeps_unreplaced_variables_literal(self):
        config = {
            'url': 'https://example.com/hook',
            'headers': '{"X-Time": "$timestamp"}',
        }

        command = CurlGenerator().generate_pwsh_curl(config)

        assert '-H "X-Time: `$timestamp"' in command
