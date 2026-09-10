# -*- coding: utf-8 -*-
# from odoo import http
import sys
from unittest import result
import logging
import json
import time
import base64

_logger = logging.getLogger(__name__)
from odoo import http
from odoo.http import request
from .payment_class_NBE import Payment
from .payment_class_NBE_REST import Payment_REST
from .payment_class_qnb import PaymentQNB
from .kashier_class import Kashier
from .payment_class_fawry import PaymentFawry
from .payment_class_AAIB import AAIB
from .payment_class_misr import PaymentMisr
import requests
import jinja2
import os
from datetime import datetime
from datetime import timedelta
import pathlib

searchpath = pathlib.Path(__file__).parent.resolve()
templateLoader = jinja2.FileSystemLoader(searchpath=searchpath)
TEMPLATEENV = jinja2.Environment(loader=templateLoader)


class PaymentRequest(http.Controller):

    @http.route('/checkout/order-pay/<string:order_id>/', type='http', auth="public", methods=['GET'], website=True)
    def request_value(self, **kw):

        order_id = request.env['transaction'].sudo().search([('name', '=', kw['order_id'])], )
        base_url = request.env['ir.config_parameter'].sudo().get_param('web.base.url')
        if not order_id:
            return

        order_id = order_id[-1]
        link_created = order_id.link_created

        valid_till = order_id.link_validity
        link_type = order_id.account_id.api_url
        company_id = order_id.account_id.company_id
        context = {
            "company_id": company_id,
            "order_id": order_id,
            "account": order_id.account_id,
            "order": order_id,

        }

        if order_id.state == 'not_processed' or order_id.state == 'failed':

            if link_created:
                if link_created + timedelta(hours=valid_till) <= datetime.now():

                    order_id.link_active = False

                    return request.render("sita_payment_integration.link_expired", context)

                else:
                    account_id = order_id.account_id
                    bank = order_id.account_id.bank_name
                    try:
                        if bank == 'NBE':
                            print("NBE")
                            return self.redirect_home_NBE(base_url, account_id, order_id, link_type, company_id)


                        elif bank == 'Kashier':
                            return self.redirect_home_Kashier(base_url, account_id, order_id, link_type, company_id)

                            # return request.render("sita_payment_integration.home_kashier", context)


                        elif bank == "QNB":
                            return self.redirect_home_QNB(base_url, account_id, order_id, link_type, company_id)

                        elif bank == "Fawry":
                            print("In Fawry")
                            return self.redirect_home_Fawary(base_url, account_id, order_id, link_type, company_id)
                        elif bank == "AAIB":
                            print("in AAIB")
                            return self.redirect_home_AAIB(base_url, account_id, order_id, link_type, company_id)
                        elif bank == 'Misr':
                            return self.redirect_home_Misr(base_url, account_id, order_id, link_type, company_id)

                        else:
                            _logger.info("Unknown bank type for order_id %s", order_id.name)



                    except Exception as e:
                        _logger.error("bank session failed for order id %s", e,order_id.name)

                        context = {
                            'error': e,
                            'order_id': order_id,
                            "company_id": company_id,
                            "account": order_id.account_id,
                            "order": order_id,

                        }
                        return request.render("sita_payment_integration.session_failed", context)

        else:
            return self.handel_other_states(context)

    def handel_other_states(self, context):

        order_id = context.get('order_id')

        if order_id.state == 'done':
            template_name = "sita_payment_integration.payment_done"


        elif order_id.state == 'failed':
            template_name = "sita_payment_integration.payment_failed"

        elif order_id.state == 'pending':
            template_name = "sita_payment_integration.payment_pending"

        elif order_id.state == 'expired':
            template_name = "sita_payment_integration.link_expired"


        else:
            _logger.error("error can't recognise order state %s", order_id.state)
            template_name = "sita_payment_integration.payment_pending"

        return request.render(template_name, context)

    @http.route('/merchatCallbakPage', type='http', auth="public", methods=['POST'],csrf=False)
    def webhook_response(self, **kw):
        data = json.loads(request.httprequest.data)

        _logger.info("webhook data received %s", data)

        if data:
            if data.get('merchantRefNumber'): # Fawry Weebhook
                order_id = request.env['transaction'].sudo().search([('name','=',data.get('merchantRefNumber'))])
                if order_id:
                    user_id = order_id.user_id
                    if data.get('orderStatus') == 'NEW':
                        state = 'not_processed'
                    elif data.get('orderStatus') == 'PAID':
                        state = 'done'
                    elif data.get('orderStatus') == 'FAILED':
                        state = 'failed'
                    elif data.get('orderStatus') == 'CANCELED':
                        state = 'failed'
                    elif data.get('orderStatus') == 'REFUNDED':
                        state = 'refunded'
                    elif data.get('orderStatus') == 'EXPIRED':
                        state = 'expired'
                    elif data.get('orderStatus') == 'PARTIAL_REFUNDED':
                        state = 'partially_refunded'
                    else:
                        state = order_id.state
                    _logger.info("Updating order %s with state %s", order_id.name, state)
                    if state in ['refunded', 'partially_refunded']:
                        return request.make_response("OK", headers=[("Content-Type", "text/plain")])
                    order_id.sudo().write({
                        'fawry_ref': data.get('fawryRefNumber'),
                        'fawry_payment_method': data.get('paymentMethod'),
                        'state': state,
                        'amount_charged': data.get('paymentAmount'),
                    })
                    order_id.with_user(user_id).message_post(body="Received webhook with data: {}".format(data))

                else:
                    _logger.error("webhook_response: No order found for merchantRefNumber %s", data.get('merchantRefNumber'))
            elif data.get('invoice_id'):
                order_id = request.env['transaction'].sudo().search([('invoice_id','=',str( data.get('invoice_id')))])
                if order_id:
                    if data.get('invoice_status') == 'PAID':
                        state = 'done'
                    else:
                        state = 'not_processed'
                    order_id.sudo().write({
                        'state': state,
                    })
                else:
                    _logger.error("webhook_response: No order found for invoice_id %s", data.get('invoice_id'))

        else:
            _logger.error("webhook_response called with empty data %",data)
        _logger.info("webhook_response called with data: %s", data)
        return request.make_response("OK", headers=[("Content-Type", "text/plain")])

    @http.route('/success_payment', type='http', auth="none", methods=['POST','GET'])
    def success_transaction(self, **kw):
        _logger.info("success_payment called with data: %s", kw)

        # print("kw.get("")", kw.get('merchantRefNumber'))
        if kw.get('merchantOrderId'):
            order_id = request.env['transaction'].sudo().search([('name', '=', kw.get('merchantOrderId'))],limit=1)
        elif kw.get('transient_token'):
            # print("")
            decoded_data = self.extract_client_library(kw.get('transient_token'))
            print("decoded_data", decoded_data)
            _logger.info("Decoded data: %s", decoded_data)
            order_id = request.env['transaction'].sudo().search([('client_ref_info', '=', decoded_data['details']['clientReferenceInformation']['code'])], limit=1)
            if order_id:
                _logger.info("Decoded data ID: %s", decoded_data['id'])
                order_id.sudo().write({
                    'transaction_id': decoded_data['id']
                })
                if decoded_data['status'] == 'AUTHORIZED':
                    order_id.sudo().write({
                        'transient_token': decoded_data,
                        'transient_token_status': decoded_data['status'],
                        'state': 'done'
                    })
                elif decoded_data['status'] == 'DECLINED':
                    order_id.sudo().write({
                        'transient_token': decoded_data,
                        'transient_token_status': decoded_data['status'],
                        'state': 'failed'
                    })
                else:
                    order_id.sudo().write({
                        'transient_token': decoded_data,
                        'transient_token_status': decoded_data['status'],
                    })
                context = {
                    'order_id': order_id,
                    "company_id": order_id.account_id.company_id,
                    "account": order_id.account_id,
                    "order": order_id,

                }
                return self.handel_other_states(context)

            # print("decoded_data",decoded_data)
            _logger.info("order_id: %s", order_id)
        elif kw.get('merchantRefNumber'):
            order_id = request.env['transaction'].sudo().search([('name', '=', kw.get('merchantRefNumber'))],limit=1)
        elif kw.get("order_id"):
            order_id = request.env['transaction'].sudo().search([('name', '=', kw.get("order_id"))],limit=1)
        elif kw.get("invoice_id"):
            order_id = request.env['transaction'].sudo().search([('invoice_id', '=', str(kw.get("invoice_id")))],limit=1)

        else:
            result_indicator = kw.get('resultIndicator','')
            if result_indicator:
                order_id = request.env['transaction'].sudo().search([('success_indicator', '=', result_indicator)])
                base_url = request.env['ir.config_parameter'].sudo().get_param('web.base.url')
                # print("order_id",order_id)
                _logger.info("order_id: %s", order_id)
            else:
                order_id = None
        if order_id:
            context = {
                'order_id': order_id,
                "company_id": order_id.account_id.company_id,
                "account": order_id.account_id,
                "order": order_id,

            }
            # print("context", context)
            order_id.sudo().get_order_state()
            # print("order_id after update state", order_id.state)
            _logger.info("order_id in success transaction: %s", order_id)
            return self.handel_other_states(context)

    def redirect_home_NBE(self, base_url, account_id, order_id, link_type, company_id):
        try:
            valid_till = order_id.link_validity
            if 'rest' in account_id.api_url:
                _logger.info("nbe v100 rest")

                # "rest v 100"
                payment=Payment_REST(account_id.integration_username, account_id.integration_password,
                              account_id.merchant_id, order_id.name, account_id.api_url, base_url)
                session_dict=payment.authorize(order_id.currency_id.name, order_id.name, order_id.amount)
                template_name="sita_payment_integration.home_nbe_rest"
            else:
                # "nvp v 65"

                payment = Payment(account_id.integration_username, account_id.integration_password,
                              account_id.merchant_id, order_id.name, account_id.api_url, base_url)
                session_dict = payment.authorize(order_id.currency_id.name, order_id.name, order_id.amount)
                template_name ="sita_payment_integration.home_nbe"


            transaction_vals = {
                'session_id': payment.session_id if hasattr(payment, 'session_id') else None,
                'session_version': payment.session_version if hasattr(payment,
                                                                      'session_version') else None,
                'success_indicator': payment.success_indicator if hasattr(payment,
                                                                          'success_indicator') else None,
                'result': payment.result if hasattr(payment, 'result') else None,
            }

            order_id.write(transaction_vals)
            context = {
                'link_type': link_type,
                'session_id': payment.session_id,
                'order_id': order_id.name,
                'session_version': payment.session_version,
                'merchant_name': account_id.merchant_id,
                'amount': order_id.amount,
                'currency': order_id.currency_id.name,
                'description': order_id.payment_subject.replace("\n", "\t"),
                'client_name': order_id.client_name,
                'client_email': order_id.client_email,
                'reservation_id': order_id.reservation_id,
                "company_id": company_id,
                "account": order_id.account_id,
                "order": order_id,
                "test": True if 'test' in order_id.account_id.api_url else False,
            }
            print("context",context)

            return request.render(template_name, context)
        except Exception as e:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            _logger.error("bank session NBE failed %s,%s,%s,%s,%s for order_id %s", e, exc_type, exc_obj, exc_tb,
                          order_id.name)

    def redirect_home_Kashier(self, base_url, account_id, order_id, link_type, company_id):
        try:
            valid_till = order_id.link_validity

            payment = Kashier(account_id.integration_username, account_id.integration_password,
                              account_id.secret_key, account_id.merchant_id, account_id.api_url, base_url,
                              session_id=None)
            _logger.info("payment %s",payment)
            expiration_date = (datetime.now() + timedelta(hours=valid_till)).isoformat()


            if not order_id.session_id:
                payment.authorize(order_id.currency_id.name, order_id.name, order_id.amount,
                                  expiration_date, base_url, order_id.client_email,
                                  order_id.client_mobile)
                transaction_vals = {
                    'session_id': payment.session_id if hasattr(payment, 'session_id') else None,
                    'session_url': payment.session_url if hasattr(payment, 'session_url') else None,
                    'target_transaction_id': payment.targetTransactionId if hasattr(payment,
                                                                                    'targetTransactionId') else None,
                }


                order_id.write(transaction_vals)


            context = {
                'link_type': link_type,
                'session_id': order_id.session_id,
                'order_id': order_id.name,
                'merchant_name': account_id.merchant_id,
                'amount': order_id.amount,
                'currency': order_id.currency_id.name,
                'description': order_id.payment_subject.replace("\n", "\t"),
                'client_name': order_id.client_name,
                "customer_email": order_id.client_email,
                "customer_reference": order_id.client_mobile,
                'reservation_id': order_id.reservation_id,
                "company_id": company_id,
                "account": order_id.account_id,
                "order": order_id,
                "session_url": order_id.session_url,
            }

            return request.render("sita_payment_integration.home_kashier", context)
        except Exception as e:

            exc_type, exc_obj, exc_tb = sys.exc_info()
            _logger.error("bank session Kashier failed %s,%s,%s,%s,%s for order_id %s", e, exc_type, exc_obj, exc_tb,
                          order_id.name)

    def redirect_home_QNB(self, base_url, account_id, order_id, link_type, company_id):
        try:
            payment = PaymentQNB(account_id.integration_username, account_id.integration_password,
                                 account_id.merchant_id, order_id.name, account_id.api_url, base_url)

            session_dict = payment.authorize(order_id.currency_id.name, order_id.name, order_id.amount)

            transaction_vals = {
                'session_id': payment.session_id if hasattr(payment, 'session_id') else None,
                'session_version': payment.session_version if hasattr(payment,
                                                                      'session_version') else None,
                'success_indicator': payment.success_indicator if hasattr(payment,
                                                                          'success_indicator') else None,
                'result': payment.result if hasattr(payment, 'result') else None,
            }

            order_id.write(transaction_vals)
            context = {
                'link_type': link_type,
                'session_id': payment.session_id,
                'order_id': order_id.name,
                'session_version': payment.session_version,
                'merchant_name': account_id.merchant_id,
                'amount': order_id.amount,
                'currency': order_id.currency_id.name,
                'description': order_id.payment_subject.replace("\n", "\t"),
                'client_name': order_id.client_name,
                'client_email': order_id.client_email,
                'reservation_id': order_id.reservation_id,
                "company_id": company_id,
                "account": order_id.account_id,
                "order": order_id,
            }
            return request.render("sita_payment_integration.home_qnb", context)
        except Exception as e:

            exc_type, exc_obj, exc_tb = sys.exc_info()
            _logger.error("bank session QNB failed %s,%s,%s,%s,%s for order_id %s", e, exc_type, exc_obj, exc_tb,
                          order_id.name)

    def extract_client_library(self,jwt_token: str) -> str:
        """Extract the clientLibrary URL and clientLibraryIntegrity  from the CyberSource JWT payload."""
        parts = jwt_token.split('.')
        # Fix base64 padding
        payload_b64 = parts[1]
        payload_b64 += '=' * (4 - len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        _logger.info("payloadffffffffffff %s", payload)
        print("payload in extract_client_library",payload)
        return payload
    def redirect_home_Misr(self,base_url, account_id, order_id, link_type, company_id):
        try:
            # valid_till = order_id.link_validity
            payment = PaymentMisr(account_id.integration_username, account_id.integration_password,
                              account_id.merchant_id, order_id.name, link_type, base_url,account_id.secret_key)
            session_dict = payment.authorize(order_id.currency_id.name, order_id.amount,account_id.api_url)
            print("session_dict",session_dict)

            payload = self.extract_client_library(session_dict)
            # print("payload['ctx'][0]['data']['clientReferenceInformation']['code']",payload['ctx'][0]['data']['clientReferenceInformation']['code'])
            session_expired_ts = int(order_id.session_expired) if order_id.session_expired else 0

            needs_refresh = (
                    not order_id.client_ref_info
                    or not order_id.jwt_session
                    or session_expired_ts <= int(time.time())
            )

            if needs_refresh:
                order_id.sudo().write({
                    "client_ref_info": payload['ctx'][0]['data']['clientReferenceInformation']['code'],
                    "session_expired": str(payload['exp']),
                    "jwt_session": session_dict,
                })
            else:
                print("in else of redirect_home_Misr")
                # payload = None
                payload = self.extract_client_library(order_id.jwt_session)
                session_dict = order_id.jwt_session
            print("payload['ctx'][0]['data']['clientLibrary']",payload['ctx'][0]['data']['clientLibrary'])
            print("payload['ctx'][0]['data']['clientLibraryIntegrity']",payload['ctx'][0]['data']['clientLibraryIntegrity'])
            context = {
                # 'link_type': link_type,
                'order_id': order_id.name,
                'merchant_name': account_id.merchant_id,
                'amount': order_id.amount,
                'currency': order_id.currency_id.name,
                'client_name': order_id.client_name,
                'client_email': order_id.client_email,
                # 'reservation_id': order_id.reservation_id,
                "company_id": company_id,
                "account": order_id.account_id,
                "order": order_id,
                "jwt_token": session_dict,
                'client_library_url':  payload['ctx'][0]['data']['clientLibrary'],
                'client_library_integrity': payload['ctx'][0]['data']['clientLibraryIntegrity'],
            }

            return request.render("sita_payment_integration.home_misr", context)
        except Exception as e:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            _logger.error("Bank Misr  failed %s,%s,%s,%s,%s for order_id %s", e, exc_type, exc_obj, exc_tb,
                          order_id.name)



    def redirect_home_Fawary(self,base_url, account_id, order_id, link_type, company_id):
        try:
            # valid_till = order_id.link_validity
            payment = PaymentFawry(account_id.integration_username, account_id.integration_password,
                              account_id.merchant_id, order_id.name, link_type, base_url)
            session_dict = payment.authorize(order_id.currency_id.name, order_id.amount,order_id.client_mobile,order_id.client_email)
            context = {
                'link_type': link_type,
                'order_id': order_id.name,
                'merchant_name': account_id.merchant_id,
                'amount': order_id.amount,
                'currency': order_id.currency_id.name,
                'client_name': order_id.client_name,
                'client_email': order_id.client_email,
                'reservation_id': order_id.reservation_id,
                "company_id": company_id,
                "account": order_id.account_id,
                "order": order_id,
                "session_url": session_dict,
                "test": True if 'test' in order_id.account_id.api_url else False,
            }

            return request.render("sita_payment_integration.home_fawry", context)
        except Exception as e:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            _logger.error("fawry  failed %s,%s,%s,%s,%s for order_id %s", e, exc_type, exc_obj, exc_tb,
                          order_id.name)

    def redirect_home_AAIB(self,base_url, account_id, order_id, link_type, company_id):
        try:
            # valid_till = order_id.link_validity
            payment = AAIB(account_id.integration_username, account_id.integration_password,
                                   account_id.secret_key, order_id.name, link_type, base_url)
            session_dict = payment.authorize(order_id.currency_id.name, order_id.amount, order_id.client_name,
                                             order_id.client_email)
            first_name, last_name = order_id.client_name.split(" ", 1)
            # transaction_vals = {
            #     'invoice_id': str(session_dict['data']['invoice_id']) if hasattr(session_dict, 'invoice_id') else None,
            # }
            print("str(session_dict['data']['invoice_id'])",str(session_dict['data']['invoice_id']))
            order_id.sudo().write({
                'invoice_id': str(session_dict['data']['invoice_id']),
            })
            print("order_id",order_id.invoice_id)
            context = {
                'link_type': link_type,
                'order_id': order_id.name,
                'merchant_name': account_id.merchant_id,
                'amount': order_id.amount,
                'currency': order_id.currency_id.name,
                'client_first_name': first_name,
                'client_last_name': last_name,
                'client_email': order_id.client_email,
                'reservation_id': order_id.reservation_id,
                "company_id": company_id,
                "account": order_id.account_id,
                "order": order_id,
                "session_url": session_dict['data']['checkout_url'],
                "test": True if 'test' in order_id.account_id.api_url else False,
            }
            #
            return request.render("sita_payment_integration.home_aaib", context)
        except Exception as e:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            _logger.error("AAIB  failed %s,%s,%s,%s,%s for order_id %s", e, exc_type, exc_obj, exc_tb,
                          order_id.name)

