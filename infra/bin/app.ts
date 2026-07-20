import * as cdk from 'aws-cdk-lib';
import { config } from '../config';
import { CertStack } from '../lib/cert-stack';
import { AppStack } from '../lib/app-stack';

const app = new cdk.App();
const preview = process.env.TAMLIL_PREVIEW === '1';

if (preview) {
  // Preview: default *.cloudfront.net URL only — no cert, no Route 53, no
  // DNS changes. Multi-user Basic Auth still applies but falls back to a
  // single guessable placeholder credential when no users file is found
  // (per-user credentials are normally read from .users.deploy, or the
  // path in TAMLIL_USERS_FILE; see lib/app-stack.ts).
  //
  // Preview mode is for `cdk synth`/validation ONLY — it must never be
  // deployed: it uses a guessable credential yet still provisions a real
  // DataBucket + Lambda with TAMLIL_STORAGE=s3. It gets a DISTINCT stack
  // id ('TamlilAppPreview') so `cdk deploy` in preview mode can never
  // update-in-place / clobber the production 'TamlilApp' stack.
  console.warn(
    '⚠️  PREVIEW mode: synth/validation only — do NOT deploy ' +
      '(guessable creds, no custom domain).',
  );
  new AppStack(app, 'TamlilAppPreview', {
    env: { account: config.account, region: config.appRegion },
    domainName: config.domainName,
    zoneName: config.zoneName,
    hostedZoneId: config.hostedZoneId,
    preview: true,
  });
} else {
  // ACM for CloudFront MUST live in us-east-1.
  const certStack = new CertStack(app, 'TamlilCert', {
    env: { account: config.account, region: config.certRegion },
    domainName: config.domainName,
    zoneName: config.zoneName,
    hostedZoneId: config.hostedZoneId,
    crossRegionReferences: true,
  });

  new AppStack(app, 'TamlilApp', {
    env: { account: config.account, region: config.appRegion },
    crossRegionReferences: true,
    domainName: config.domainName,
    zoneName: config.zoneName,
    hostedZoneId: config.hostedZoneId,
    certificate: certStack.certificate,
  });
}
