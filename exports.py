#Import your callable scripts here
import json
import os
import traceback
import urllib.error
import urllib.request

import test_suite

# Token scope for Microsoft Foundry chat completions (card 45452). To try Sofy's scope, pass scope='https://ai.azure.com/.default'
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


def _get_foundry_token(scope=FOUNDRY_SCOPE):
    """Bearer token of the app's identity: FOUNDRY_CLIENT_ID, or the app's own AZURE_CLIENT_ID while it is not set yet."""
    from azure.identity import ManagedIdentityCredential
    client_id = os.environ.get('FOUNDRY_CLIENT_ID') or os.environ.get('AZURE_CLIENT_ID')
    return ManagedIdentityCredential(client_id=client_id).get_token(scope).token


# Microsoft Foundry test (card 45452): sends one chat completion with the app's identity and returns the answer
def test_foundry_chat(sofy, model=None, prompt='Say hello in one short sentence.', endpoint=None, scope=FOUNDRY_SCOPE):
    endpoint = endpoint or os.environ.get('FOUNDRY_ENDPOINT')
    if not model or not endpoint:
        return "FAILURE: pass 'model' (the deployment name), and 'endpoint' when FOUNDRY_ENDPOINT is not set"
    print(f"Foundry endpoint: {endpoint}, FOUNDRY_CLIENT_ID set: {'FOUNDRY_CLIENT_ID' in os.environ}")
    try:
        req = urllib.request.Request(
            endpoint.rstrip('/') + '/openai/v1/chat/completions',
            data=json.dumps({'model': model, 'messages': [{'role': 'user', 'content': prompt}]}).encode('utf-8'),
            headers={'Authorization': f'Bearer {_get_foundry_token(scope)}', 'Content-Type': 'application/json'},
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            return 'SUCCESS: ' + json.loads(resp.read())['choices'][0]['message']['content']
    except urllib.error.HTTPError as e:
        return f"FAILURE: Foundry returned {e.code}: {e.read().decode('utf-8', 'replace')}"
    except Exception as e:
        print(traceback.format_exc())
        return f"FAILURE: {e}"
