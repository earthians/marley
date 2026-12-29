import responses

import frappe

from healthcare.regional.india.abdm.utils import abdm_request
from healthcare.tests.utils import HealthcareTestSuite, healthcare_owns_abdm_settings


class TestPatient(HealthcareTestSuite):
	def setUp(self):
		super().setUp()
		if not healthcare_owns_abdm_settings():
			self.skipTest("another app replaces ABDM Settings on this site")

	@responses.activate
	def test_aadhar_otp_flow(self):
		responses.add(
			responses.POST,
			"https://dev.abdm.gov.in/gateway/v0.5/sessions",
			json={"accessToken": "foo.bar"},
			status=200,
		)
		responses.add(
			responses.POST,
			"https://healthidsbx.abdm.gov.in/api/v1/registration/aadhaar/generateOtp",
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
	def test_authorization_token_is_not_logged_in_clear_text(self):
		secret = "super-secret-client-value"
		settings = frappe.get_doc("ABDM Settings", {"company": "_Test Company", "default": 1})
		settings.client_id = "test-client-id"
		settings.client_secret = secret
		settings.save()

		responses.add(
			responses.POST,
			"https://dev.abdm.gov.in/gateway/v0.5/sessions",
			json={"accessToken": "foo.bar", "tokenType": "bearer"},
			status=200,
		)
		responses.add(
			responses.POST,
			"https://healthidsbx.abdm.gov.in/api/v1/registration/aadhaar/generateOtp",
			json={"txnId": "37ca-41de"},
			status=200,
		)

		with self.set_user("abdm_user@marleyhealth.io"):
			abdm_request({"aadhaar": "123400001234"}, "generate_aadhaar_otp", "Health ID")

		# the real secret is read through the encrypted store and sent to the gateway
		self.assertIn(secret, responses.calls[0].request.body)

		# but it is not kept in the request log, nor the issued token in the response log
		log = frappe.get_last_doc("ABDM Request", filters={"request_name": "Authorization Token"})
		self.assertNotIn(secret, log.request or "")
		self.assertNotIn("foo.bar", log.response or "")
