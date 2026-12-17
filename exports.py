#Import your callable scripts here
import json
import os
import traceback
import urllib.error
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
