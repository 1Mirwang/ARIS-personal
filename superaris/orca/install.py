"""Register the existing local launcher and install its Orca plugins."""

import sys

from superaris.orca import Orca, OrcaError
from superaris.state import write
import native_chat
import routes


def main():
    write(routes.DATA / 'install.json', {'python': sys.executable,
          'vaultPython': getattr(sys, '_base_executable', sys.executable),
          'bridge': str(routes.PANEL / 'bridge.py'), 'vault': str(routes.PANEL / 'vault.py')})
    orca = Orca(routes.OUTPUTS)
    orca.ensure_startable(new=True)
    agents = orca.call('agent', 'installed').get('result', {}).get('agents', [])
    if any(agent.get('id') == 'pi' for agent in agents):
        native_chat.install_permissions()
        native_chat.refresh_existing()
    for folder, expected_key in [('orca-router', 'local.superaris-routes'), ('orca-panel', 'local.superaris-panel')]:
        path = str(routes.PANEL / folder)
        try:
            reply = orca.call('plugin', 'install', path, timeout=65)
        except OrcaError as error:
            item = error.response.get('error', {})
            data = item.get('data', {})
            if item.get('code') != 'approval_required' or data.get('pluginKey') != expected_key:
                raise
            grants = data.get('grants', {})
            expected = ['workspace:read'] if folder == 'orca-panel' else []
            capabilities = grants.get('capabilities')
            if (grants.get('execution') != 'trusted-worker' or not isinstance(capabilities, list)
                    or [item.get('kind') if isinstance(item, dict) else item for item in capabilities] != expected):
                raise ValueError('Unexpected Orca plugin capabilities.')
            reply = orca.call('plugin', 'install', path, '--approve', data['approvalFingerprint'], timeout=65)
        result = reply['result']['plugin']
        print(f'{result["pluginKey"]} {result["version"]}: {result["status"]}', flush=True)


if __name__ == '__main__':
    main()
