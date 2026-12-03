"""Extract actual native code dependencies without importing output strings."""
import pytest

from tests import page_blocks as p


PAGE = """
function actual(){return 'actual'}
function callback(){return 'callback'}
function ghost(){throw Error('not executed')}
function inner(){return 'inner'}
"""


def test_literals_comments_and_inline_html_handlers_are_not_executable_dependencies():
    body = r'''function render(){
      // ghost()
      /* ghost */
      const id='ghost', html="<button onclick='ghost()'>ghost</button>";
      const pattern=/ghost[\\/]/g;
      return actual();
    }'''
    assert p._needs(body, PAGE) == ['actual']


def test_template_expressions_nested_templates_callbacks_and_division_remain_real_code():
    body = r'''function render(){
      const view=`ghost() ${actual()} ${`ghost ${inner()}`} ${[1].map(callback)}`;
      return 100 / actual();
    }'''
    assert p._needs(body, PAGE) == ['actual', 'inner', 'callback']


def test_a_real_dependency_swallowed_by_catch_is_still_loaded_and_executed():
    page = PAGE + "function render(){try{return actual()}catch(e){return 'WRONG'}}"
    out, taken = p.run('', 'console.log(render())', page=page)
    assert out.strip() == 'actual' and 'actual' in taken


def test_native_cabinet_and_height_id_do_not_pull_their_quoted_handlers():
    assert 'loadProject' not in p._needs(p.function('renderProjectsList'), p.core.PAGE)
    assert 'siteHeightDialog' not in p._needs(p.function('siteHeightForget'), p.core.PAGE)
    assert 'siteHeightClose' in p._needs(p.function('siteHeightForget'), p.core.PAGE)


def test_real_overdeep_dependency_graph_keeps_the_original_limit():
    page = '\n'.join('function fn%d(){return fn%d()}' % (i, i + 1) for i in range(42))
    page += '\nfunction fn42(){return 42}'
    with pytest.raises(AssertionError, match='цепочка глубже 40'):
        p._piece_with_deps('fn0', page, '')
