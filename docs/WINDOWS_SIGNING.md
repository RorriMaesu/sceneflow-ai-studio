# Signing a Windows release

Local test builds use the normal `windows_release.py build` command and report `unsigned` in `installer-build.json`. To build a publisher-signed release, add the signing options below to your usual release command. The build signs the installed launcher before packaging it, then signs the finished installer before calculating its checksum. Windows must verify both signatures and their timestamps before the builder replaces the previous release.

## Use an existing publisher certificate

Use a public code-signing certificate with access to its private key through the Windows Personal certificate store. A hardware token may ask its owner to unlock the key. This PowerShell command shows the public thumbprints of available signing identities.

```powershell
Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Select-Object Subject,Thumbprint,NotAfter
```

Append `--sign --certificate-sha1 YOUR_CERTIFICATE_THUMBPRINT` to the build command. For a certificate in the machine's Personal store, also add `--machine-certificate`. The thumbprint identifies the certificate. The file signature and RFC 3161 timestamp use SHA-256.

## Use Microsoft Artifact Signing

The publisher needs an Azure subscription, an approved identity, a **Public Trust** certificate profile, and a signed-in identity with the **Artifact Signing Certificate Profile Signer** role. Microsoft offers individual validation in the US and Canada. Before enrolling, review the current monthly fee and the publisher identity that will appear on the certificate. [Microsoft account setup](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart) · [Pricing tiers](https://learn.microsoft.com/en-us/azure/artifact-signing/how-to-change-sku)

Install Microsoft's x64 signing client on the release PC and create its metadata JSON with the account endpoint, account name and certificate profile name. Sign in to the authorized Azure account using a credential supported by the client. Keep credentials in that client. The release builder accepts only the metadata file path. [Signing client setup and metadata example](https://learn.microsoft.com/en-us/azure/artifact-signing/how-to-signing-integrations)

Append `--sign --artifact-metadata "T:\Signing\metadata.json" --artifact-dlib "T:\Signing\x64\Azure.CodeSigning.Dlib.dll"` to the build command, substituting the actual paths. The builder locates the x64 Windows SDK SignTool on this PC. You can pass `--signtool` to select a specific executable. Signing needs online access to the timestamp service and, for this option, the Azure endpoint. End users can install the resulting offline package.

After building, right-click the downloaded installer, choose **Properties**, and open **Digital Signatures** to inspect the publisher. The installed `SceneFlowSetup.exe` also carries the publisher signature. Windows evaluates SmartScreen reputation separately. [Microsoft's Windows signing guidance](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options)
