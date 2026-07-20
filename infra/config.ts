export interface TamlilConfig {
  domainName: string;
  zoneName: string;
  hostedZoneId: string;
  account: string; // AWS account id
  appRegion: string; // region for S3 + Lambda + the app stack (CloudFront distribution)
  certRegion: string; // ACM for CloudFront MUST live in us-east-1
}

/**
 * Deployment targets. Every value is environment-specific, so nothing real is
 * committed here — set these before `cdk synth` / `cdk deploy` (deploy.sh
 * reads the same variables):
 *
 *   TAMLIL_DOMAIN_NAME    fully-qualified app hostname, e.g. transcription.example.com
 *   TAMLIL_ZONE_NAME      the Route 53 hosted zone it lives in, e.g. example.com
 *   TAMLIL_HOSTED_ZONE_ID that zone's id, e.g. Z0123456789ABCDEFGHIJ
 *   CDK_DEFAULT_ACCOUNT   target AWS account id (set automatically by the CDK CLI
 *                         when credentials are configured)
 *   CDK_DEFAULT_REGION    app region (deploy.sh pins it via AWS_REGION)
 *
 * The placeholder defaults below are deliberately non-functional: they let
 * `cdk synth` in preview mode run offline, and a real deploy against them
 * fails fast rather than touching someone else's account. The hosted zone is
 * referenced by fixed attributes (not a lookup) so `cdk synth` needs no AWS
 * credentials.
 */
export const config: TamlilConfig = {
  domainName: process.env.TAMLIL_DOMAIN_NAME ?? 'transcription.example.com',
  zoneName: process.env.TAMLIL_ZONE_NAME ?? 'example.com',
  hostedZoneId: process.env.TAMLIL_HOSTED_ZONE_ID ?? 'ZEXAMPLEHOSTEDZONE',
  account: process.env.CDK_DEFAULT_ACCOUNT ?? '000000000000',
  appRegion: process.env.CDK_DEFAULT_REGION ?? 'eu-central-1',
  certRegion: process.env.TAMLIL_CERT_REGION ?? 'us-east-1',
};
