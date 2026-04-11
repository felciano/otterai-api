from requests_toolbelt.multipart.encoder import MultipartEncoder
import xml.etree.ElementTree as ET
import requests
import json

from otterai.models import Folder, Speech


class OtterAIException(Exception):
    pass

class OtterAI:
    API_BASE_URL = 'https://otter.ai/forward/api/v1/'
    S3_BASE_URL = 'https://s3.us-west-2.amazonaws.com/'

    def __init__(self):
        self._session = requests.Session()
        self._userid = None
        self._cookies = None

    def _is_userid_invalid(self):
        if not self._userid:
            return True
        return False

    def _handle_response(self, response, data=None):
        if data:
            return {'status': response.status_code, 'data': data}
        try:
            return {'status': response.status_code, 'data': response.json()}
        except ValueError:
            return {'status': response.status_code, 'data': {}}

    def login(self, username, password):
        # API URL
        auth_url = OtterAI.API_BASE_URL + 'login'
        # Query Parameters
        payload = {'username': username}
        # Basic Authentication
        self._session.auth = (username, password)
        # GET
        response = self._session.get(auth_url, params=payload)
        # Check
        if response.status_code != requests.codes.ok:
            return self._handle_response(response)
        # Set userid & cookies
        self._userid = response.json()['userid']
        self._cookies = response.cookies.get_dict()

        return self._handle_response(response)

    def get_user(self):
        # API URL
        user_url = OtterAI.API_BASE_URL + 'user'
        # GET
        response = self._session.get(user_url)

        return self._handle_response(response)

    def get_speakers(self):
        # API URL
        speakers_url = OtterAI.API_BASE_URL + 'speakers'
        if self._is_userid_invalid():
            raise OtterAIException('userid is invalid')      
        # Query Parameters
        payload = {'userid': self._userid}
        # GET
        response = self._session.get(speakers_url, params=payload)

        return self._handle_response(response)
    
    def get_speeches(self, folder=0, page_size=45, source="owned", last_load_ts=None, modified_after=None):
        speeches_url = OtterAI.API_BASE_URL + 'speeches'
        if self._is_userid_invalid():
            raise OtterAIException('userid is invalid')
        payload = {'userid': self._userid,
                'folder': folder,
                'page_size': page_size,
                'source': source}
        if last_load_ts is not None:
            # Otter's API silently returns 0 results for non-integer
            # pagination tokens, so coerce to int.
            payload['last_load_ts'] = int(last_load_ts)
        if modified_after is not None:
            # Same gotcha: float modified_after values silently produce
            # an empty response. Cast to int so callers never hit it.
            payload['modified_after'] = int(modified_after)
        response = self._session.get(speeches_url, params=payload)
        return self._handle_response(response)

    def iter_speeches(self, modified_after=None, folder=0, page_size=45, source="owned"):
        """Yield Speech objects, paginating through the full list.

        Hides the ``last_load_ts`` cursor-handling that ``get_speeches``
        exposes. Terminates when the server sets ``end_of_list``, returns
        an empty batch, or reuses a pagination token (defensive guard).

        Args:
            modified_after: Optional Unix timestamp (int or float — cast
                internally). When provided, only speeches modified after
                this time are returned.
            folder: Folder ID filter (0 = all folders).
            page_size: Requested page size (server may override).
            source: Source filter (default "owned").

        Yields:
            Speech: one typed Speech per record, with duplicates removed.
                Pages overlap because Otter's ``last_load_ts`` cursor is
                timestamp-inclusive, so consecutive pages re-emit speeches
                around the boundary. Dedup is done here so callers get a
                clean stream.

        Raises:
            OtterAIException: if any page request returns a non-200 status.
        """
        # Otter's pagination is quirky in two ways:
        #
        # 1. Passing ``modified_after`` on the very first call (with no
        #    cursor) causes the API to return an undocumented short
        #    result with ``end_of_list=True``. To get the real full set
        #    the first call must omit ``modified_after`` (when the
        #    caller isn't explicitly filtering).
        # 2. On every call AFTER the first, ``modified_after`` IS
        #    required — omitting it returns 400 "missing modified_after".
        #    The server also treats 0 as missing, so fall back to 1.
        #
        # So we track whether the caller wanted a filter and only
        # auto-inject ``modified_after=1`` on subsequent pages.
        caller_after = None if not modified_after else modified_after

        last_load_ts = None
        seen_tokens = set()
        seen_otids = set()
        first_call = True

        while True:
            if first_call and caller_after is None:
                request_after = None
            else:
                request_after = caller_after if caller_after is not None else 1

            resp = self.get_speeches(
                folder=folder,
                page_size=page_size,
                source=source,
                last_load_ts=last_load_ts,
                modified_after=request_after,
            )
            first_call = False

            status = resp.get('status')
            if status != 200:
                raise OtterAIException(
                    f"get_speeches returned status {status}"
                )
            data = resp.get('data', {}) or {}
            batch = data.get('speeches', []) or []

            new_in_batch = 0
            for raw in batch:
                otid = raw.get('otid')
                if otid and otid in seen_otids:
                    continue
                if otid:
                    seen_otids.add(otid)
                new_in_batch += 1
                yield Speech.from_api_dict(raw)

            if not batch:
                break
            if data.get('end_of_list', False):
                break
            next_token = data.get('last_load_ts')
            if next_token is None or next_token in seen_tokens:
                break
            # Defensive: if a whole page produced nothing new after dedup,
            # we're stuck in an overlap loop and should bail.
            if new_in_batch == 0:
                break
            seen_tokens.add(next_token)
            last_load_ts = next_token

    def get_folder_map(self):
        """Return dict[folder_id, Folder] — typed wrapper over get_folders().

        Raises:
            OtterAIException: if the underlying call returns non-200.
        """
        resp = self.get_folders()
        status = resp.get('status')
        if status != 200:
            raise OtterAIException(
                f"get_folders returned status {status}"
            )
        folders_raw = (resp.get('data', {}) or {}).get('folders', []) or []
        return {f['id']: Folder.from_api_dict(f) for f in folders_raw}

    def get_speech(self, speech_id, otid=None):
        # API URL
        speech_url = OtterAI.API_BASE_URL + 'speech'
        if self._is_userid_invalid():
            raise OtterAIException('userid is invalid')
        # Query Params
        payload = {'userid': self._userid, 'otid': otid or speech_id, 'speech_id': speech_id}
        # GET
        response = self._session.get(speech_url, params=payload)

        return self._handle_response(response)

    def query_speech(self, query, speech_id, size=500):
        # API URL
        query_speech_url = OtterAI.API_BASE_URL + 'advanced_search'
        # Query Params
        payload = {'query': query, "size": size, "otid": speech_id}
        # GET
        response = self._session.get(query_speech_url, params=payload)

        return self._handle_response(response)

    def upload_speech(self, file_name, content_type='audio/mp4'):
        # API URL
        speech_upload_params_url = OtterAI.API_BASE_URL + 'speech_upload_params'
        speech_upload_prod_url = OtterAI.S3_BASE_URL + 'speech-upload-prod'
        finish_speech_upload = OtterAI.API_BASE_URL + 'finish_speech_upload'

        if self._is_userid_invalid():
            raise OtterAIException('userid is invalid')

        # First grab upload params (aws data)
        payload = {'userid': self._userid}
        response = self._session.get(speech_upload_params_url, params=payload)

        if response.status_code != requests.codes.ok:
            return self._handle_response(response)

        response_json = response.json()
        params_data = response_json['data']

        # Send options (precondition) request
        prep_req = requests.Request('OPTIONS', speech_upload_prod_url).prepare()
        prep_req.headers['Accept'] = '*/*'
        prep_req.headers['Connection'] = 'keep-alive'
        prep_req.headers['Origin'] = 'https://otter.ai'
        prep_req.headers['Referer'] = 'https://otter.ai/'
        prep_req.headers['Access-Control-Request-Method'] = 'POST'
        # POST
        response = self._session.send(prep_req)

        if response.status_code != requests.codes.ok:
            return self._handle_response(response)
        
        # Post file to bucket
        # TODO: test for large files (this should stream)
        fields = {}
        params_data['success_action_status'] = str(params_data['success_action_status'])
        del params_data['form_action']
        fields.update(params_data)
        fields['file'] = (file_name, open(file_name, mode='rb'), content_type)
        multipart_data = MultipartEncoder(fields=fields)
        # POST
        response = requests.post(speech_upload_prod_url, data=multipart_data,
            headers={'Content-Type': multipart_data.content_type})

        if response.status_code != 201:
            return self._handle_response(response)

        # Pase xml response
        xmltree = ET.ElementTree(ET.fromstring(response.text))
        xmlroot = xmltree.getroot()
        # TODO: clean this up
        location = xmlroot[0].text
        bucket = xmlroot[1].text
        key = xmlroot[2].text

        # Call finish api
        payload = {'bucket': bucket, 'key': key, 'language': 'en', 'country': 'us', 'userid': self._userid}
        response = self._session.get(finish_speech_upload, params=payload)

        return self._handle_response(response)

    def download_speech(self, otid, name=None, fileformat="txt,pdf,mp3,docx,srt"):
        # API URL
        download_speech_url = OtterAI.API_BASE_URL + 'bulk_export'
        if self._is_userid_invalid():
            raise OtterAIException('userid is invalid')
        # Query Params
        payload = {'userid': self._userid}
        # POST
        data = {'formats': fileformat, "speech_otid_list": [otid]}
        headers = {'x-csrftoken': self._cookies['csrftoken'], "referer": "https://otter.ai/"}
        response = self._session.post(download_speech_url, params=payload, headers=headers, data=data)
        #filename 
        filename = (name if not name==None else otid) + "." + ("zip" if "," in fileformat else fileformat)
        if response.ok:
            with open(filename, "wb") as f:
                f.write(response.content)
        else:
            raise OtterAIException(f"Got response status {response.status_code} when attempting to download {otid}")
        return self._handle_response(response, data={"filename": filename})

    def move_to_trash_bin(self, speech_id):
        # API URL
        move_to_trash_bin_url = OtterAI.API_BASE_URL + 'move_to_trash_bin'
        if self._is_userid_invalid():
            raise OtterAIException('userid is invalid')
        # Query Params
        payload = {'userid': self._userid}
        # POST
        data = {'otid': speech_id}
        headers = {'x-csrftoken': self._cookies['csrftoken']}
        response = self._session.post(move_to_trash_bin_url, params=payload, headers=headers, data=data)

        return self._handle_response(response)

    def create_speaker(self, speaker_name):
        # API URL
        create_speaker_url = OtterAI.API_BASE_URL + 'create_speaker'
        if self._is_userid_invalid():
            raise OtterAIException('userid is invalid')
        # Query Parameters
        payload = {'userid': self._userid}
        # POST
        data = {'speaker_name': speaker_name}
        headers = {'x-csrftoken': self._cookies['csrftoken']}
        response = self._session.post(create_speaker_url, params=payload, headers=headers, data=data)

        return self._handle_response(response)

    def get_notification_settings(self):
        # API URL
        notification_settings_url = OtterAI.API_BASE_URL + 'get_notification_settings'
        response = self._session.get(notification_settings_url)
        
        return self._handle_response(response)

    def list_groups(self):
        # API URL
        list_groups_url = OtterAI.API_BASE_URL + 'list_groups'
        if self._is_userid_invalid():
            raise OtterAIException('userid is invalid')
        # Query Parameters
        payload = {'userid': self._userid}
        # GET
        response = self._session.get(list_groups_url, params=payload)

        return self._handle_response(response)

    def get_folders(self):
        # API URL
        folders_url = OtterAI.API_BASE_URL + 'folders'
        if self._is_userid_invalid():
            raise OtterAIException('userid is invalid')
        # Query Parameters
        payload = {'userid': self._userid}
        # GET
        response = self._session.get(folders_url, params=payload)

        return self._handle_response(response)

    def speech_start(self):
        # API URL
        speech_start_uel = OtterAI.API_BASE_URL + 'speech_start'
        ### TODO
        # In the browser a websocket session is opened
        # wss://ws.aisense.com/api/v2/client/speech?token=ey...
        # The speech_start endpoint returns the JWT token

    def stop_speech(self):
        # API URL
        speech_finish_url = OtterAI.API_BASE_URL + 'speech_finish'
