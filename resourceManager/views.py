from itertools import chain

from django.shortcuts import render
from django.http import HttpResponse, HttpResponseBadRequest
from pprint import pprint
from django.views.decorators.csrf import csrf_exempt
from useroperations.models import Wfs, Wms, InspireDownloads, Layer, WfsFeaturetype
from searchCatalogue.settings import PROXIES
from django.core.mail import send_mail
from Geoportal.settings import HOSTNAME, INTERNAL_SSL, HTTP_OR_SSL, DEFAULT_FROM_EMAIL, INSPIRE_ATOM_DIR, INSPIRE_ATOM_ALIAS
from django.utils.translation import gettext as _
from email.utils import parseaddr
import json
import re
import urllib
import requests
import shutil
import os
import environ

from django.utils.text import get_valid_filename


@csrf_exempt
def download(request):

    env = environ.Env()
    environ.Env.read_env()

    if request.META['HTTP_HOST'] not in ["127.0.0.1","localhost",HOSTNAME]:
        return HttpResponse('Only internal requests!')

    #body = (json.loads(request.body.decode('utf-8')))

    # this needs to be ascii because then open function in line 104
    # somehow uses ascii by default which is not changeable in binary mode (wb)
    body_decoded = request.body.decode('ascii','ignore')

    download_request = InspireDownloads()
    whitelist = []
    response = ""
    message = ""
    download = ""
    numURLs = 0
    secured = 0

    try:
        body = json.loads(body_decoded)
    except ValueError:
        return HttpResponse('Value error while decoding request body')

    # input validation
    if not re.match('^[0-9]{1,10}$', body['user_id']):
        return HttpResponseBadRequest('user_id should be an integer with max 10 digits')

    if not parseaddr(body['user_email']):
        return HttpResponseBadRequest('email not valid')

    if not re.match(r'^\d{13}$', str(body['timestamp'])):
        return HttpResponseBadRequest('timestamp should be an integer with 13 digits')

    if not re.match('^[A-Za-z0-9.-_]+$', body['scriptname']):
        return HttpResponseBadRequest('scriptname not valid, use A-Z a-z 0-9 . - _')

    if not re.match('^[A-Za-z0-9-]+$', body['uuid']):
        return HttpResponseBadRequest('uuid not valid, use A-Z a-z 0-9 -')

    if not re.match('^[A-Za-z0-9-]+$', body['session_id']):
        return HttpResponseBadRequest('sessionid not valid, use A-Z a-z 0-9 -')
    
    if len(body['urls']) > 20:
        return HttpResponse('Max 20 tiles allowed', status=409)

    

    downloadurl = urllib.parse.urlparse(urllib.parse.unquote(body['urls'][0]))
    #print(downloadurl)
    #print(downloadurl.hostname)
    #print(downloadurl.query)


    #check if it is an internal server, if so only internal email address will have access
    #if re.match('.*\lkvk.saarland.de$', downloadurl.hostname):??
    if re.match(r'.*\.saarland$', downloadurl.hostname):
        #print("rlp")
        if not re.match(r'.*\.saarland.de$',body['user_email'].split("@")[1]):
            #print("no rlp email")
            return HttpResponse('User is not allowed to access this ressource',status=403)
    #else:
        #print("not rlp")


    # check if user is allowed to access layer
    refererparams = urllib.parse.parse_qs(urllib.parse.unquote(request.META['HTTP_REFERER']))
    resourceType = refererparams["generateFrom"][0] # wmlayer = layer ; metadata = featuretype
    #print(refererparams)
    #print(resourceType)
    #ressource_id = refererparams["ressource_id"][0]
    #resourceType = refererparams["generateFrom"][0] # wmlayer = layer ; metadata = featuretype

    if resourceType == "wmslayer":
        resourceType="layer"
        resource_ids = [refererparams["layerid"][0]]
        service_id = Layer.objects.get(layer_id=resource_ids[0]).fkey_wms_id
        secured_service_hash = Wms.objects.get(wms_id=service_id).wms_owsproxy
        #print(service_id)
    elif resourceType == "wfs":
        resourceType="featuretype"
        wfs_id = refererparams["wfsid"][0]
        # Ticket #8406: wfs may have multiple featuretypes
        # Although the typeNames parameter should be the same for all urls,
        # we extract and check the parameter from all urls to protect against malformed requests.
        featuretype_names = set()
        for url in body['urls']:
            query = urllib.parse.urlparse(urllib.parse.unquote(url)).query
            query_dict = urllib.parse.parse_qs(query)
            featuretype_names.update(chain.from_iterable(map(lambda s: s.split(","), query_dict.get("typeNames", []))))
        #Ticket #7352: Including inspire_download=1 to enable logic for wfs
        #Currently a working workaround since the flag is only supposed to be set once for our services
        #For an adeqequate solution we'd need the featuretype_id here -> Delivered from php -> js (data)-> request params
        #Alternatively -> Change select conditions to make sure the correct ft is selected 
        # Ticket #8406: a wfs may have multiple featuretypes, so expect multiple rows from the database
        resource_ids = WfsFeaturetype.objects.filter(
            fkey_wfs_id=wfs_id, featuretype_name__in=featuretype_names, inspire_download=1
        ).values_list("featuretype_id", flat=True)
        secured_service_hash = Wfs.objects.get(wfs_id=wfs_id).wfs_owsproxy
    else:
        return HttpResponse('No security hash for service found',status=500)

    #print(secured_service_hash)

    if secured_service_hash != "" and secured_service_hash != None:
        for resource_id in resource_ids:
            permission = requests.get(
                f"{HTTP_OR_SSL}127.0.0.1/mapbender/php/mod_permissionWrapper.php?userId={body['user_id']}&resourceType={resourceType}&resourceId={str(resource_id)}",
                verify=INTERNAL_SSL,
            ).json()
            if not permission["result"]:
                return HttpResponse('User is not allowed to access this ressource',status=403)
        secured=1

    # build whitelist
    wfslist = Wfs.objects.values('wfs_getfeature').distinct()
    wmslist = Wms.objects.values('wms_getmap').distinct()
    for url in wfslist:
        parsed = urllib.parse.urlparse(url['wfs_getfeature'])
        host = '{uri.scheme}://{uri.netloc}/'.format(uri=parsed)
        whitelist.append(host)

    for url in wmslist:
        parsed = urllib.parse.urlparse(url['wms_getmap'])
        host = '{uri.scheme}://{uri.netloc}/'.format(uri=parsed)
        whitelist.append(host)

    #check whitelist
    for id,url in enumerate(body['urls']):
        numURLs = numURLs + 1
        parsed = urllib.parse.urlparse(urllib.parse.unquote(url))
        host = '{uri.scheme}://{uri.netloc}/'.format(uri=parsed)
        if host not in whitelist:
            return HttpResponse("host not in whitelist",status=418)

    # check if directory has space left
    disk = shutil.disk_usage(INSPIRE_ATOM_DIR)

    if "image" in body['urls'][0]:
        format = ".tiff"
    else:
        format = ""

    if format == ".tiff":
        if disk.free < numURLs * 60000000:
            return HttpResponse("No space left please try again later!",status=400)
    else:
        if disk.free < numURLs * 10000000:
            return HttpResponse("No space left please try again later!",status=400)

    # download and send email


    os.mkdir(INSPIRE_ATOM_DIR + body['uuid'])

    for id, url in enumerate(body['urls']):
        if "/" in body['names'][id]:
            body['names'][id] = body['names'][id].replace("/", "-")

        if secured == 0:
            #Ticket #7275: "Encoding" the +-symbol explicitely due to issues with certain servers
            #Might make sense to generally do this but for now this is only getting tested for one case 
            decoded_url = urllib.parse.unquote_plus(url)
            url_with_encoded_plus = decoded_url.replace("gml+xml", "gml%2Bxml")
            #download = requests.get(urllib.parse.unquote_plus(url,encoding='utf-8',  errors='replace'), stream=True, proxies=PROXIES, verify=False)
            download = requests.get(url_with_encoded_plus, proxies=PROXIES, verify=False)
            #print(download.raw)
        elif secured == 1:
            query = urllib.parse.urlparse(urllib.parse.unquote(url)).query
            #Ticket #7275: "Encoding" the +-symbol explicitely due to issues with certain servers
            query = query.replace("gml+xml", "gml%2Bxml")
            # transform url to local owsproxy http://localhost/owsproxy/{sessionid}/{securityhash}?{request}
            # new_url = "https://www.geoportal.saarland.de/owsproxy/"+body['session_id']+"/"+secured_service_hash+"?"+query
            #new_url = 'https://'+env("HOSTNAME",default="https://geoportal.saarland.de")+"/owsproxy/"+body['session_id']+"/"+secured_service_hash+"?"+query
            new_url = "https://127.0.0.1/owsproxy/"+body['session_id']+"/"+secured_service_hash+"?"+query
            #print(urllib.parse.urlparse(urllib.parse.unquote(url)).query)
            #print(new_url)
            download = requests.get(new_url, proxies=None, verify=False)
        else:
            return HttpResponse("Something went wrong, please contact an Admin",status=500)

        with open(INSPIRE_ATOM_DIR + body['uuid'] + '/' + get_valid_filename(body['names'][id]) + format, mode='wb') as out_file:
            out_file.write(download.content)
        del download

    shutil.make_archive(INSPIRE_ATOM_DIR + 'InspireDownload_' + body['uuid'], 'zip',
                        INSPIRE_ATOM_DIR + body['uuid'])
    shutil.rmtree(INSPIRE_ATOM_DIR + body['uuid'])

    if body['lang'] == 'de':
        message = "Dies ist Ihre Inspire Download Anfrage! Der Link wird für 24 Stunden gültig sein!" + "\n Link: " \
                  + HTTP_OR_SSL + HOSTNAME + INSPIRE_ATOM_ALIAS + 'InspireDownload_' + body['uuid'] + '.zip'
    else:
        message = "This is your Inspire Download request! The Link will be valid  for 24 hours!" + "\n Link: " \
                  + HTTP_OR_SSL + HOSTNAME + INSPIRE_ATOM_ALIAS + 'InspireDownload_' + body['uuid'] + '.zip'

    download_request.user_id = body['user_id']
    download_request.user_email = body['user_email']
    download_request.service_name = body['names'][0].split("Teil",1)[0]
    download_request.no_of_tiles = numURLs
    download_request.save()


    send_mail(
        _("Inspire Download"),
        _("Hello ") + body['user_name'] +
        ", \n \n" +
        message,
        DEFAULT_FROM_EMAIL,
        [body['user_email']],
        fail_silently=False,
        )

    return HttpResponse("all done")
