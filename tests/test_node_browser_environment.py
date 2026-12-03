"""Import fixtures execute native session parsing and real event methods."""
import page_blocks

from node_browser import EMPTY_WINDOW


def test_import_browser_keeps_native_session_parsing_and_event_delivery():
    state = page_blocks.run_json(EMPTY_WINDOW + 'const inputs={};', """
        let received=0;
        window.addEventListener('calculation-settled',()=>received++);
        window.dispatchEvent(new Event('calculation-settled'));
        console.log(JSON.stringify({session:telegramSession,
          contextSession:telegramResultContext().session,received,
          hash:window.location.hash,origin:window.location.origin}));
    """)
    assert state == {'session': '', 'contextSession': '', 'received': 1,
                     'hash': '', 'origin': 'http://127.0.0.1'}
