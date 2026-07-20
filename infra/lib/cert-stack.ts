import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as acm from 'aws-cdk-lib/aws-certificatemanager';
import * as route53 from 'aws-cdk-lib/aws-route53';

interface CertStackProps extends cdk.StackProps {
  domainName: string;
  zoneName: string;
  hostedZoneId: string;
}

/**
 * Issues the ACM certificate for the CloudFront distribution. ACM certs used
 * by CloudFront must live in us-east-1, independent of the app stack's
 * region — hence a separate stack (paired with `crossRegionReferences: true`
 * on both stacks so AppStack can consume `certificate` across regions).
 *
 * The hosted zone is referenced by fixed attributes (NOT `fromLookup`), so
 * `cdk synth` succeeds with no AWS credentials — `fromLookup` would need to
 * call the Route 53 API at synth time.
 */
export class CertStack extends cdk.Stack {
  public readonly certificate: acm.ICertificate;

  constructor(scope: Construct, id: string, props: CertStackProps) {
    super(scope, id, props);

    const zone = route53.HostedZone.fromHostedZoneAttributes(this, 'Zone', {
      hostedZoneId: props.hostedZoneId,
      zoneName: props.zoneName,
    });

    this.certificate = new acm.Certificate(this, 'Cert', {
      domainName: props.domainName,
      validation: acm.CertificateValidation.fromDns(zone),
    });
  }
}
