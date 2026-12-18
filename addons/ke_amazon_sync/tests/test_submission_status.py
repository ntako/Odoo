from types import SimpleNamespace

from odoo.tests.common import TransactionCase, tagged

from ..services.sp_api_client import _check_submission


@tagged('post_install', '-at_install')
class TestSubmissionStatus(TransactionCase):
    """Prezzo e quantità: una modifica rifiutata da Amazon non deve risultare "OK"."""

    def test_invalid_is_an_error(self):
        response = SimpleNamespace(payload={'status': 'INVALID', 'issues': [
            {'code': '1', 'message': 'avviso', 'severity': 'WARNING'},
            {'code': '90220', 'message': 'valore mancante', 'severity': 'ERROR'}]})
        with self.assertRaisesRegex(ValueError, r'^rifiutato da Amazon: \[90220\] valore mancante$'):
            _check_submission(response)

    def test_accepted_with_issues_is_ok(self):
        response = SimpleNamespace(payload={'status': 'ACCEPTED', 'issues': [
            {'code': '1', 'message': 'vecchio errore', 'severity': 'ERROR'}]})
        self.assertIs(_check_submission(response), response)
