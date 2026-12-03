"""Extract actual native code dependencies without importing output strings."""
import subprocess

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


@pytest.mark.parametrize('expression,setup', [
    ('value++ / actual() / 2', 'let value=8;'),
    ('value-- / actual() / 2', 'let value=8;'),
    ('value++/actual()/2', 'let value=8;'),
    ('value--/actual()/2', 'let value=8;'),
    ('++value / actual() / 2', 'let value=7;'),
    ('--value / actual() / 2', 'let value=9;'),
    ('(8) / actual() / 2', ''),
    ('(value) / actual() / 2', 'const value=8;'),
    ('value() / actual() / 2', 'const value=()=>8;'),
    ('value.return / actual() / 2', 'const value={return:8};'),
    ('value.if(true) / actual() / 2', 'const value={if:()=>8};'),
    ('`${value++/actual()/2}`', 'let value=8;'),
    ('`${value--/actual()/2}`', 'let value=8;'),
    ('`${(8) / actual() / 2}`', ''),
])
def test_division_keeps_its_executed_dependency_even_when_catch_would_hide_its_loss(expression, setup):
    body = f"function render(){{try{{{setup}return {expression};}}catch(e){{return 'WRONG'}}}}"
    page = 'function actual(){return 2}\n' + body
    oracle = subprocess.run(['node', '-e', page + '\nconsole.log(render())'],
                            capture_output=True, text=True, check=True).stdout.strip()
    assert oracle == '2'
    assert p._needs(body, page) == ['actual']
    out, taken = p.run('', 'console.log(render())', page=page)
    assert out.strip() == oracle and 'actual' in taken


@pytest.mark.parametrize('statement', [
    "if(true) /ghost/.test('ghost');",
    "if(Boolean(actual())) /ghost/.test('ghost');",
    "while(false) /ghost/.test('ghost');",
    "for(let n=0;n<1;n++) /ghost/.test('ghost');",
    "with({}) /ghost/.test('ghost');",
])
def test_regex_after_control_header_masks_its_literal_but_keeps_nested_header_calls(statement):
    body = 'function render(){' + statement + 'return actual()}'
    page = "function actual(){return 2}\nfunction ghost(){throw Error('literal')}\n" + body
    oracle = subprocess.run(['node', '-e', page + '\nconsole.log(render())'],
                            capture_output=True, text=True, check=True).stdout.strip()
    assert oracle == '2'
    assert p._needs(body, page) == ['actual']
    out, taken = p.run('', 'console.log(render())', page=page)
    assert out.strip() == oracle and 'actual' in taken and 'ghost' not in taken


def test_control_regex_braces_do_not_end_template_interpolation_early():
    # This checks lexical masking on the complete piece. The older function
    # extractor's separate brace balancing is deliberately outside this case.
    body = "function render(){return `${(()=>{if(true) /}}/.test('}}');return actual()})()}`}"
    page = 'function actual(){return 2}\n' + body
    oracle = subprocess.run(['node', '-e', page + '\nconsole.log(render())'],
                            capture_output=True, text=True, check=True).stdout.strip()
    assert oracle == '2'
    assert p._needs(body, page) == ['actual']


def test_control_regex_in_nested_template_keeps_real_header_and_return_dependencies():
    body = "function render(){return `${(()=>{if(Boolean(actual())) /ghost/.test('ghost');return actual()})()}`}"
    page = "function actual(){return 2}\nfunction ghost(){throw Error('literal')}\n" + body
    oracle = subprocess.run(['node', '-e', page + '\nconsole.log(render())'],
                            capture_output=True, text=True, check=True).stdout.strip()
    assert oracle == '2'
    assert p._needs(body, page) == ['actual']
    out, taken = p.run('', 'console.log(render())', page=page)
    assert out.strip() == oracle and 'actual' in taken and 'ghost' not in taken
