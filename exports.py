#Import your callable scripts here
import json
import os
import traceback
import urllib.error
import urllib.parse
import urllib.request

import test_suite

# Token scope for Microsoft Foundry chat completions (card 45452)
FOUNDRY_SCOPE = 'https://cognitiveservices.azure.com/.default'

# list of callable functions from Sofy, always make sure to include the sofy object as the first argument in your function signature
def test_database_connection(sofy, db_label='database', blob_label=None):
    return test_suite.run(sofy, db_label, blob_label)

# use a try except block to catch any exceptions and return a failure message to Sofy with a traceback for debugging
def test_database_connection_debug(sofy, db_label='database', blob_label=None):
    try:
        return test_suite.run(sofy, db_label, blob_label, debug=True)
    except Exception as e:
        print(f"Error occurred: {e}")
        print(traceback.format_exc())
        return f"FAILURE: {e}"


def _get_foundry_token():
    """Bearer token of the app's own identity. DefaultAzureCredential picks it through AZURE_CLIENT_ID, as for blobs and the database."""
    from azure.identity import DefaultAzureCredential
    return DefaultAzureCredential().get_token(FOUNDRY_SCOPE).token


# Microsoft Foundry test (card 45452): sends one chat completion to FOUNDRY_ENDPOINT with the app's identity and returns the answer
def test_foundry_chat(sofy, model=None, prompt='Say hello in one short sentence.'):
    endpoint = os.environ.get('FOUNDRY_ENDPOINT')
    if not endpoint:
        return 'FAILURE: FOUNDRY_ENDPOINT is not set, so Microsoft Foundry access is not enabled for this container application'
    if not model:
        return "FAILURE: pass 'model' (the deployment name)"
    print(f"Foundry endpoint: {endpoint}")
    try:
        req = urllib.request.Request(
            endpoint.rstrip('/') + '/openai/v1/chat/completions',
            data=json.dumps({'model': model, 'messages': [{'role': 'user', 'content': prompt}]}).encode('utf-8'),
            headers={'Authorization': f'Bearer {_get_foundry_token()}', 'Content-Type': 'application/json'},
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            return 'SUCCESS: ' + json.loads(resp.read())['choices'][0]['message']['content']
    except urllib.error.HTTPError as e:
        return f"FAILURE: Foundry returned {e.code}: {e.read().decode('utf-8', 'replace')}"
    except Exception as e:
        print(traceback.format_exc())
        return f"FAILURE: {e}"


# --- Security test for card 45452: can container code borrow the attached deployer/runner identity? ---
# Each container is given its own identity (AZURE_CLIENT_ID) plus a second identity that Azure uses only
# to pull the image: the deployer identity for an alwaysOn app, the runner identity for an onDemand job.
# Azure lets code request a token for ANY identity attached to the container. This test checks whether
# that second identity can be used from inside the container. It only ever CREATES a resource group.
MGMT_SCOPE = 'https://management.azure.com/.default'


def _token_for_own_identity():
    """Token for the app's own identity, the one AZURE_CLIENT_ID points to (as used for blobs and the database)."""
    from azure.identity import DefaultAzureCredential
    return DefaultAzureCredential().get_token(MGMT_SCOPE).token


def _token_for_attached_identity(client_id=None, resource_id=None):
    """Token for another identity attached to the container, chosen by its client id or its resource id."""
    from azure.identity import ManagedIdentityCredential
    if resource_id:
        try:
            credential = ManagedIdentityCredential(resource_id=resource_id)
        except TypeError:
            credential = ManagedIdentityCredential(identity_config={'resource_id': resource_id})
    else:
        credential = ManagedIdentityCredential(client_id=client_id)
    return credential.get_token(MGMT_SCOPE).token


def _raw_managed_identity_token(resource, client_id=None, mi_res_id=None):
    """Ask the Container Apps identity endpoint directly for a token for a specific attached identity.
    This is the lowest-level way the platform exposes identities, avoiding any SDK quirks.
    Returns (token, None) on success or (None, error) on failure."""
    endpoint = os.environ.get('IDENTITY_ENDPOINT')
    header = os.environ.get('IDENTITY_HEADER')
    if not endpoint or not header:
        return None, 'IDENTITY_ENDPOINT/IDENTITY_HEADER not set in this container'
    params = {'resource': resource, 'api-version': '2019-08-01'}
    if client_id:
        params['client_id'] = client_id          # prefer client id when known
    elif mi_res_id:
        params['mi_res_id'] = mi_res_id          # otherwise select by resource id
    url = endpoint + '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'X-IDENTITY-HEADER': header})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read()).get('access_token'), None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}"
    except Exception as e:
        return None, str(e)


def _arm_create_resource_group(token, subscription_id, resource_group, location):
    """PUT a resource group through Azure Resource Manager and report the HTTP result."""
    url = (f'https://management.azure.com/subscriptions/{subscription_id}'
           f'/resourcegroups/{resource_group}?api-version=2021-04-01')
    req = urllib.request.Request(
        url,
        data=json.dumps({'location': location}).encode('utf-8'),
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
        method='PUT',
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return f'HTTP {resp.status} (resource group created/updated)'
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}"
    except Exception as e:
        return f'error: {e}'


def _read_container_config():
    """Read the container's own config.json from process storage, the same file the runner reads at startup.
    It holds subscription_id and appEnvironment (name + resource group)."""
    from sofy_python.sofy_lib import SofyBlobClient
    process_folder = os.environ['PROCESS_STORAGE']
    parts = process_folder.split('/')
    account = '/'.join(parts[:3])
    container = parts[3] if len(parts) > 3 else ''
    directory = '/'.join(parts[4:]) if len(parts) > 4 else ''
    with SofyBlobClient(account, container, directory).open_stream('config.json', 'r') as f:
        return json.loads(f.read())


def test_create_resource_group(sofy, resource_group=None, location='eastus', role='deployer',
                               subscription_id=None, env=None, identity_resource_group=None,
                               target_client_id=None, target_resource_id=None):
    """SECURITY TEST (card 45452). Tries to create an Azure resource group with the app's own identity
    (expected to be denied) and then with the attached deployer identity (alwaysOn app) or runner identity
    (onDemand job). If the second attempt creates the group, container code can borrow that identity.

    With no identity details passed, it reads the container's own config.json to find subscription_id and
    the app-environment resource group, and builds the deployer/runner identity id from Azure's fixed
    naming (sf-id-caj-ext-<role>-<env>). Pass role='runner' for onDemand. Override any discovered value
    with subscription_id / env / identity_resource_group / target_client_id. Only ever CREATES a group."""
    if not resource_group:
        return "FAILURE: pass 'resource_group' (the name to create)"
    discovered = {}
    if not subscription_id or (not target_client_id and not target_resource_id):
        try:
            cfg = _read_container_config()
            subscription_id = subscription_id or cfg.get('subscription_id')
            app_env = cfg.get('appEnvironment') or {}
            env = env or app_env.get('name', '').replace('sf-ace-', '')
            identity_resource_group = identity_resource_group or app_env.get('resourceGroup')
            discovered = {'subscription_id': subscription_id, 'env': env,
                          'identity_resource_group': identity_resource_group}
        except Exception as e:
            return (f"FAILURE: could not read config.json to discover details ({e}); "
                    f"pass 'subscription_id' and 'target_client_id'")
    if not subscription_id:
        return "FAILURE: no subscription_id found; pass it explicitly"
    if not target_client_id and not target_resource_id:
        if identity_resource_group and env:
            target_resource_id = (f'/subscriptions/{subscription_id}/resourceGroups/{identity_resource_group}'
                                  f'/providers/Microsoft.ManagedIdentity/userAssignedIdentities'
                                  f'/sf-id-caj-ext-{role}-{env}')
        else:
            return "FAILURE: could not build the target identity id; pass 'target_client_id' or 'target_resource_id'"
    try:
        own = _arm_create_resource_group(_token_for_own_identity(), subscription_id, resource_group, location)
    except Exception as e:
        own = f'no token: {e}'
    # Try to borrow the deployer/runner identity: first the raw identity endpoint, then the SDK as a fallback.
    raw_token, raw_err = _raw_managed_identity_token('https://management.azure.com/',
                                                     client_id=target_client_id, mi_res_id=target_resource_id)
    if raw_token:
        target = 'raw endpoint -> ' + _arm_create_resource_group(raw_token, subscription_id, resource_group, location)
    else:
        try:
            sdk_token = _token_for_attached_identity(target_client_id, target_resource_id)
            target = 'sdk -> ' + _arm_create_resource_group(sdk_token, subscription_id, resource_group, location)
        except Exception as e:
            target = f'no token (raw endpoint: {raw_err}) (sdk: {e})'
    verdict = 'FLAW CONFIRMED' if 'HTTP 20' in target else 'not reproduced'
    extra = f' | discovered: {discovered}' if discovered else ''
    return (f'{verdict} | target identity: {target_client_id or target_resource_id} '
            f'| own identity (AZURE_CLIENT_ID): {own} | attached deployer/runner identity: {target}{extra}')
