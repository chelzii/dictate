"""Optional XVF3800 routing for the reSpeaker Flex two-channel firmware."""
import json
import re
import shutil
import subprocess


def read_flex_routes():
    """Read the output mux once at startup, off the F9 path. Never write to the DSP."""
    tool = shutil.which('xvf_host')
    if not tool:
        return {}
    try:
        result = subprocess.check_output([tool, 'AUDIO_MGR_OP_ALL', '--pid', '0x001c'],
                                         timeout=1, stderr=subprocess.DEVNULL, text=True)
        match = re.search(r'^AUDIO_MGR_OP_ALL:\s*(\[.*\])', result, re.M)
        values = json.loads(match[1]) if match else []
        if len(values) != 12:
            return {}
        # Three (category, source) pairs per output. PK0 is used by the 2-channel firmware.
        routes = {'FL': values[:2], 'FR': values[6:8]}
        if [7, 3] in routes.values():
            # If ASR is disabled category 7 carries a single microphone's AEC residual.
            flag = subprocess.check_output([tool, 'AEC_ASROUTONOFF', '--pid', '0x001c'],
                                           timeout=1, stderr=subprocess.DEVNULL, text=True)
            if not re.search(r'^AEC_ASROUTONOFF:\s*\[1\]', flag, re.M):
                routes = {key: output for key, output in routes.items() if output != [7, 3]}
        return routes
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def flex_channel(source, routes, mode):
    """Choose the DSP's moving beam by role, independent of which USB side carries it."""
    product = source.proplist.get('device.product.name') or source.description
    if ('reSpeaker Flex XVF3800' not in product or '2Ch' not in product
            or source.channel_list != ['front-left', 'front-right'] or mode == 'mix'):
        return None
    # [8,0] and [8,1] mirror [6,3] on the standard Flex firmware.
    enhanced = next((side for side, output in routes.items()
                     if output in ([6, 3], [8, 0], [8, 1])), None)
    asr = next((side for side, output in routes.items() if output == [7, 3]), None)
    return (asr or enhanced) if mode == 'asr' else (enhanced or asr)



def is_asr(routes, channel):
    return bool(channel and routes[channel] == [7, 3])
