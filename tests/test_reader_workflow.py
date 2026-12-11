"""Reader regressions: platform shells, useful DOM, and evidence-free answers."""
import asyncio
import unittest
from time import monotonic
from unittest.mock import AsyncMock, MagicMock, patch

from travelai.adapters import webpages
from travelai.adapters.collection import Collection
from travelai.adapters.crawler_worker import BrowserGuard, fetch_one, read_only_post, wait_for_content
from travelai.planning import ai
from travelai.planning.models import AssistantRequest


class ReaderWorkflowTests(unittest.TestCase):
    def test_social_shell_cannot_be_reported_as_an_article(self):
        shell = '<title>小红书</title><nav>发现 登录</nav><footer>' + '互联网备案 版权信息 上海公司地址 '*30 + '</footer>'
        with self.assertRaises(webpages.PageError) as error:
            webpages.clean_html(shell, url='https://www.xiaohongshu.com/search_result_ai?keyword=test')
        self.assertEqual(error.exception.code, 'content_not_loaded')

    def test_verification_is_not_a_shop_list(self):
        with self.assertRaises(webpages.PageError) as error:
            webpages.clean_html('<title>验证中心</title><main>请完成身份核实</main>',
                               url='https://www.dianping.com/hangzhou/ch10/g117')
        self.assertEqual(error.exception.code, 'verification_required')

    def test_share_redirect_uses_platform_parser_and_keeps_final_source(self):
        short = 'https://xhslink.com/fixture123'
        final = 'https://www.xiaohongshu.com/explore/abcdef123456?xsec_token=share%2Ftoken'
        html = '<script>window.__INITIAL_STATE__={"note":{"noteDetailMap":{"abcdef123456":{"note":{"noteId":"abcdef123456","title":"公开面包笔记","desc":"公开面包店的实读内容，不是页脚"}}}}}</script>'
        with patch('travelai.adapters.crawler_worker.read_http', return_value={'url': final, 'body': html, 'headers': {}}):
            page = fetch_one(short, 'http', monotonic()+5)
        self.assertEqual(page['url'], final)
        self.assertEqual(page['platform'], '小红书')
        self.assertIn('公开面包店', page['text'])

    def test_share_redirect_cannot_turn_platform_footer_into_body(self):
        html = '<title>小红书</title><p>' + '互联网备案版权公司地址 '*30 + '</p>'
        with patch('travelai.adapters.crawler_worker.read_http', return_value={
            'url': 'https://www.xiaohongshu.com/search_result_ai?keyword=test', 'body': html, 'headers': {}}):
            with self.assertRaises(webpages.PageError) as error:
                fetch_one('https://xhslink.com/fixture123', 'http', monotonic()+5)
        self.assertEqual(error.exception.code, 'content_not_loaded')

    def test_public_article_can_coexist_with_a_login_overlay(self):
        prose = '这里是可公开阅读的城市指南正文，介绍地点与出行方式。'*10
        page = webpages.clean_html(f'<title>旅行指南</title><aside>请先登录</aside><article><p>{prose}</p></article><div role="dialog">请先登录</div>')
        self.assertIn(prose, page['text'])
        self.assertNotIn('请先登录', page['text'])

    def test_waits_for_delayed_dom_instead_of_accepting_empty_shell(self):
        page = MagicMock()
        prose = '延迟加载的公开正文，其中包含真实来源信息。'*10
        page.content = AsyncMock(side_effect=['<main></main>', f'<article><p>{prose}</p></article>', f'<article><p>{prose}</p></article>'])
        with patch('travelai.adapters.crawler_worker.asyncio.sleep', new=AsyncMock()):
            result = asyncio.run(wait_for_content(page, 'https://example.org/guide', monotonic()+5))
        self.assertIn(prose, result['text'])
        self.assertEqual(page.content.await_count, 3)

    def test_only_known_read_endpoints_accept_post(self):
        self.assertTrue(read_only_post('https://edith.xiaohongshu.com/api/sns/web/v1/search/notes'))
        for url in ['https://edith.xiaohongshu.com/api/sns/web/v1/note/like',
                    'https://evil.example/api/sns/web/v1/search/notes',
                    'https://www.dianping.com/account/delete']:
            self.assertFalse(read_only_post(url))

    def test_browser_keeps_read_only_post_and_cookies_on_native_transport(self):
        page = MagicMock()
        guard = BrowserGuard('https://www.xiaohongshu.com/search_result', monotonic()+5)
        guard.page = page
        route = MagicMock()
        route.request.method = 'POST'
        route.request.resource_type = 'fetch'
        route.request.url = 'https://edith.xiaohongshu.com/api/sns/web/v1/search/notes'
        route.continue_ = AsyncMock()
        route.abort = AsyncMock()
        with patch('travelai.adapters.crawler_worker.resolve_public', return_value=(route.request.url, ('1.1.1.1',))):
            asyncio.run(guard.route(route))
        route.continue_.assert_awaited_once_with()
        route.abort.assert_not_awaited()

    def test_failed_explicit_link_does_not_reuse_historical_bakeries_or_call_model(self):
        trip = {'request': {'destination': '杭州', 'start_date': '2026-12-31', 'days': 4}, 'candidates': [], 'schedule': {'entries': []}}
        request = AssistantRequest(message='https://www.dianping.com/hangzhou/ch10/g117 帮我找第二天顺路的面包店',
                                   external_search=True, fetch_pages=True,
                                   history=[{'role': 'assistant', 'text': '早前的面包店叫无来源面包坊，在南山路很顺路'}])
        with patch.object(ai, 'invoke', new=AsyncMock()) as invoke:
            answer = asyncio.run(ai.assist(trip, request, Collection([], [], {}),
                {'places': [], 'sources': [], 'status': '页面要求完成访问验证'}, ({}, {})))
        invoke.assert_not_awaited()
        self.assertNotIn('无来源面包坊', answer['reply'])
        self.assertEqual(answer['places'], [])
        self.assertIn('独立窗口', answer['reply'])
        self.assertIn('\n- ', answer['reply'])


if __name__ == '__main__':
    unittest.main()
