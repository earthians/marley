import responses

import frappe

from healthcare.regional.india.abdm.utils import abdm_request
from healthcare.tests.utils import HealthcareTestSuite, healthcare_owns_abdm_settings

SESSIONS_URL = "https://dev.abdm.gov.in/gateway/v0.5/sessions"
AADHAAR_OTP_URL = "https://healthidsbx.abdm.gov.in/api/v1/registration/aadhaar/generateOtp"


class TestPatient(HealthcareTestSuite):
	def setUp(self):
		super().setUp()
		if not healthcare_owns_abdm_settings():
			self.skipTest("another app replaces ABDM Settings on this site")

	@responses.activate
	def test_aadhar_otp_flow(self):
		responses.add(
			responses.POST,
			SESSIONS_URL,
			json={"accessToken": "foo.bar"},
			status=200,
		)
		responses.add(
			responses.POST,
			AADHAAR_OTP_URL,
			json={"txnId": "37ca-41de"},
			status=200,
		)

		payload = {"aadhaar": "123400001234"}
		with self.set_user("abdm_user@marleyhealth.io"):
			response = abdm_request(payload, "generate_aadhaar_otp", "Health ID")
		assert "txnId" in response

	def test_client_secret_is_a_password_field(self):
		field = frappe.get_meta("ABDM Settings").get_field("client_secret")
		self.assertEqual(field.fieldtype, "Password")

	@responses.activate
	def test_client_secret_is_not_logged_in_clear_text(self):
		secret = "s3cr3t-do-not-log"
		settings = frappe.get_doc("ABDM Settings", "_Test Gateway-_Test Company")
		settings.client_secret = secret
		settings.save(ignore_permissions=True)

		responses.add(responses.POST, SESSIONS_URL, json={"accessToken": "foo.bar"}, status=200)
		responses.add(responses.POST, AADHAAR_OTP_URL, json={"txnId": "37ca-41de"}, status=200)

		payload = {"aadhaar": "123400001234"}
		with self.set_user("abdm_user@marleyhealth.io"):
			abdm_request(payload, "generate_aadhaar_otp", "Health ID")

		# The secret is really exercised: it goes out on the authorization request.
		sessions_call = next(c for c in responses.calls if "sessions" in c.request.url)
		body = sessions_call.request.body
		body = body.decode() if isinstance(body, bytes) else body
		self.assertIn(secret, body)

		# But it is never persisted in clear text in the request log ...
		for logged in frappe.get_all("ABDM Request", pluck="request"):
			if logged:
				self.assertNotIn(secret, logged)
		# ... nor echoed into an Error Log.
		for logged in frappe.get_all("Error Log", pluck="error"):
			if logged:
				self.assertNotIn(secret, logged)
