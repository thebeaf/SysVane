"""autounattend.xml for Windows installers (the same kind of options Rufus offers)."""
from __future__ import annotations

from dataclasses import dataclass
from xml.sax.saxutils import escape

NS = 'xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State"'


@dataclass
class WinOptions:
    bypass_requirements: bool = True      # TPM 2.0, Secure Boot, 4 GB RAM
    bypass_online_account: bool = True    # allow a local account during setup (BypassNRO)
    local_account: str = ""               # create this local account (blank password, must change at first sign-in)
    skip_privacy: bool = False            # answer the privacy questions with "off" (ProtectYourPC = 3)
    disable_bitlocker: bool = False       # stop automatic device encryption
    copy_region: str = ""                 # e.g. "en-US" to match this PC
    arch: str = "amd64"

    @property
    def any(self) -> bool:
        return any([self.bypass_requirements, self.bypass_online_account, self.local_account, self.skip_privacy,
                    self.disable_bitlocker, self.copy_region])


def _component(name: str, arch: str, body: str) -> str:
    return (f'    <component name="{name}" processorArchitecture="{arch}" publicKeyToken="31bf3856ad364e35" '
            f'language="neutral" versionScope="nonSxS">\n{body}    </component>\n')


def _run_sync(cmds: list[str], tag: str = "RunSynchronous", item: str = "RunSynchronousCommand") -> str:
    out = f"      <{tag}>\n"
    for i, c in enumerate(cmds, 1):
        out += (f'        <{item} wcm:action="add">\n          <Order>{i}</Order>\n'
                f"          <Path>{escape(c)}</Path>\n        </{item}>\n")
    return out + f"      </{tag}>\n"


def build(o: WinOptions) -> str:
    arch = "arm64" if o.arch == "arm64" else "amd64"
    passes = []
    if o.bypass_requirements:
        cmds = [f"reg add HKLM\\SYSTEM\\Setup\\LabConfig /v {k} /t REG_DWORD /d 1 /f"
                for k in ("BypassTPMCheck", "BypassSecureBootCheck", "BypassRAMCheck")]
        passes.append(("windowsPE", _component("Microsoft-Windows-Setup", arch, _run_sync(cmds))))
    spec = []
    if o.bypass_online_account:
        spec.append("reg add HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\OOBE /v BypassNRO /t REG_DWORD /d 1 /f")
    if o.disable_bitlocker:
        spec.append("reg add HKLM\\SYSTEM\\CurrentControlSet\\Control\\BitLocker /v PreventDeviceEncryption "
                    "/t REG_DWORD /d 1 /f")
    if spec:
        passes.append(("specialize", _component("Microsoft-Windows-Deployment", arch, _run_sync(spec))))
    oobe = ""
    if o.copy_region:
        loc = escape(o.copy_region)
        oobe += _component("Microsoft-Windows-International-Core", arch,
                           f"      <InputLocale>{loc}</InputLocale>\n      <SystemLocale>{loc}</SystemLocale>\n"
                           f"      <UILanguage>{loc}</UILanguage>\n      <UserLocale>{loc}</UserLocale>\n")
    shell = ""
    if o.skip_privacy or o.local_account:
        shell += "      <OOBE>\n"
        if o.skip_privacy:
            shell += "        <ProtectYourPC>3</ProtectYourPC>\n"
        if o.local_account:
            shell += "        <HideOnlineAccountScreens>true</HideOnlineAccountScreens>\n"
        shell += "      </OOBE>\n"
    if o.local_account:
        name = escape(o.local_account.strip()[:20])
        shell += ("      <UserAccounts>\n        <LocalAccounts>\n          <LocalAccount wcm:action=\"add\">\n"
                  f"            <Name>{name}</Name>\n            <Group>Administrators</Group>\n"
                  "            <Password>\n              <Value></Value>\n              <PlainText>true</PlainText>\n"
                  "            </Password>\n          </LocalAccount>\n        </LocalAccounts>\n      </UserAccounts>\n")
        shell += _run_sync([f'net user "{o.local_account.strip()[:20]}" /logonpasswordchg:yes',
                            "net accounts /maxpwage:unlimited"],
                           tag="FirstLogonCommands", item="SynchronousCommand").replace("<Path>", "<CommandLine>").replace(
            "</Path>", "</CommandLine>")
    if shell:
        oobe += _component("Microsoft-Windows-Shell-Setup", arch, shell)
    if oobe:
        passes.append(("oobeSystem", oobe))
    body = "".join(f'  <settings pass="{p}">\n{c}  </settings>\n' for p, c in passes)
    return f'<?xml version="1.0" encoding="utf-8"?>\n<unattend {NS}>\n{body}</unattend>\n'
