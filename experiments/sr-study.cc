/*
 * CS 268 project: Wi-Fi 5 vs. Wi-Fi 6 spatial reuse in dense WLANs.
 *
 * Two co-channel BSSs (AP1 at x=0, AP2 at x=apDistance), each with nSta
 * stations placed around their AP. Downlink UDP CBR traffic from each AP to
 * each of its stations. Each BSS can independently be 802.11ac (Wi-Fi 5) or
 * 802.11ax (Wi-Fi 6), and each 802.11ax BSS can independently enable OBSS_PD
 * spatial reuse (ConstantObssPdAlgorithm).
 *
 *        STAs               STAs
 *       . . .              . . .
 *        AP1 ---- apDistance ---- AP2
 *
 * Output: one line starting with "RESULT " holding a JSON object with the
 * configuration, per-BSS and per-STA metrics (goodput, delay percentiles,
 * loss), and PHY/MAC counters (mean data MCS, power-restricted PPDUs,
 * OBSS_PD resets, MPDU failure ratio).
 *
 * Based on examples/wireless/wifi-spatial-reuse.cc (ns-3, University of Washington).
 */

#include "ns3/applications-module.h"
#include "ns3/core-module.h"
#include "ns3/flow-monitor-module.h"
#include "ns3/internet-module.h"
#include "ns3/mobility-module.h"
#include "ns3/network-module.h"
#include "ns3/propagation-module.h"
#include "ns3/spectrum-module.h"
#include "ns3/wifi-module.h"

#include <cmath>
#include <random>
#include <iomanip>
#include <sstream>

using namespace ns3;

NS_LOG_COMPONENT_DEFINE("SrStudy");

namespace
{

struct BssCounters
{
    uint64_t dataPpdus{0};       ///< QoS data PPDUs sent by the AP in the measurement window
    double mcsSum{0};            ///< sum of MCS indices of those PPDUs
    double txPowerSumDbm{0};     ///< sum of TX power (dBm) of those PPDUs
    uint64_t restrictedPpdus{0}; ///< PPDUs sent below nominal power (OBSS_PD restriction)
    uint64_t ackedMpdus{0};      ///< MPDUs acknowledged
    uint64_t nackedMpdus{0};     ///< MPDUs negatively acknowledged in a BlockAck
    uint64_t droppedMpdus{0};    ///< MPDUs dropped at the AP MAC (queue overflow, retry limit...)
    uint64_t obssPdResets{0};    ///< OBSS_PD CCA resets at the AP
    Time lastDataTx{Seconds(0)}; ///< time of the last QoS data PPDU sent by the AP
};

std::vector<BssCounters> g_cnt;
Time g_measureStart;

bool
InWindow()
{
    return Simulator::Now() >= g_measureStart;
}

void
ApPhyTxBegin(uint32_t bss,
             double nominalDbm,
             WifiConstPsduMap psdus,
             WifiTxVector txVector,
             double txPowerW)
{
    if (!InWindow() || psdus.empty())
    {
        return;
    }
    bool isData = false;
    for (const auto& mpdu : *psdus.begin()->second)
    {
        if (mpdu->GetHeader().IsQosData())
        {
            isData = true;
            break;
        }
    }
    if (!isData || txVector.GetModulationClass() < WIFI_MOD_CLASS_HT)
    {
        return;
    }
    auto& c = g_cnt[bss];
    c.lastDataTx = Simulator::Now();
    c.dataPpdus++;
    c.mcsSum += txVector.GetMode().GetMcsValue();
    const double dbm = WToDbm(txPowerW);
    c.txPowerSumDbm += dbm;
    if (dbm < nominalDbm - 0.5)
    {
        c.restrictedPpdus++;
    }
}

void
ApAcked(uint32_t bss, Ptr<const WifiMpdu> mpdu)
{
    if (InWindow() && mpdu->GetHeader().IsQosData())
    {
        g_cnt[bss].ackedMpdus++;
    }
}

void
ApNacked(uint32_t bss, Ptr<const WifiMpdu> mpdu)
{
    if (InWindow() && mpdu->GetHeader().IsQosData())
    {
        g_cnt[bss].nackedMpdus++;
    }
}

void
ApDropped(uint32_t bss, WifiMacDropReason /* reason */, Ptr<const WifiMpdu> mpdu)
{
    if (InWindow() && mpdu->GetHeader().IsQosData())
    {
        g_cnt[bss].droppedMpdus++;
    }
}

void
ApObssPdReset(uint32_t bss, uint8_t, double, bool, double, double)
{
    if (InWindow())
    {
        g_cnt[bss].obssPdResets++;
    }
}

double
Percentile(const Histogram& h, double q)
{
    uint64_t total = 0;
    for (uint32_t i = 0; i < h.GetNBins(); ++i)
    {
        total += h.GetBinCount(i);
    }
    if (total == 0)
    {
        return std::nan("");
    }
    const double target = q * total;
    uint64_t acc = 0;
    for (uint32_t i = 0; i < h.GetNBins(); ++i)
    {
        acc += h.GetBinCount(i);
        if (acc >= target)
        {
            return h.GetBinEnd(i);
        }
    }
    return h.GetBinEnd(h.GetNBins() - 1);
}

std::string
Num(double v)
{
    if (std::isnan(v) || std::isinf(v))
    {
        return "null";
    }
    std::ostringstream oss;
    oss << std::setprecision(6) << v;
    return oss.str();
}

} // namespace

int
main(int argc, char* argv[])
{
    std::string std1{"ax"};
    std::string std2{"ax"};
    bool sr1{true};
    bool sr2{true};
    double obssPd{-72.0};
    double apDistance{25.0};
    uint32_t nSta{4};
    double staRadius{10.0};
    std::string placement{"random"};
    double loadMbps{100.0};
    uint32_t payload{1472};
    std::string rateCtrl{"minstrel"};
    uint32_t mcs{7};
    std::string prop{"logdist"};
    double exponent{3.5};
    double apPower{20.0};
    double staPower{15.0};
    double warmup{2.0};
    double simTime{8.0};
    bool legacyDefer{true};
    bool maxAmpdu{false};
    uint32_t seed{1};
    uint32_t run{1};
    uint32_t attempt{0};

    CommandLine cmd(__FILE__);
    cmd.AddValue("std1", "Standard of BSS 1: ac or ax", std1);
    cmd.AddValue("std2", "Standard of BSS 2: ac or ax", std2);
    cmd.AddValue("sr1", "Enable OBSS_PD spatial reuse in BSS 1 (ax only)", sr1);
    cmd.AddValue("sr2", "Enable OBSS_PD spatial reuse in BSS 2 (ax only)", sr2);
    cmd.AddValue("obssPd", "OBSS_PD threshold (dBm), in [-82, -62]", obssPd);
    cmd.AddValue("apDistance", "AP-to-AP distance (m)", apDistance);
    cmd.AddValue("nSta", "Stations per BSS", nSta);
    cmd.AddValue("staRadius", "Max STA-to-AP distance (m)", staRadius);
    cmd.AddValue("placement", "STA placement: random (uniform in disc), ring, edge, far", placement);
    cmd.AddValue("load", "Offered downlink load per BSS (Mbit/s)", loadMbps);
    cmd.AddValue("payload", "UDP payload size (bytes)", payload);
    cmd.AddValue("rate", "Rate control: minstrel, ideal or constant", rateCtrl);
    cmd.AddValue("mcs", "MCS for constant rate control", mcs);
    cmd.AddValue("prop", "Propagation loss: logdist or friis", prop);
    cmd.AddValue("exponent", "Path loss exponent for logdist", exponent);
    cmd.AddValue("apPower", "AP TX power (dBm)", apPower);
    cmd.AddValue("staPower", "STA TX power (dBm)", staPower);
    cmd.AddValue("warmup", "Warm-up time before measurement (s)", warmup);
    cmd.AddValue("simTime", "Measurement duration (s)", simTime);
    cmd.AddValue("legacyDefer",
                 "VHT PHYs defer to HE PPDUs above CCA sensitivity (L-SIG deferral)",
                 legacyDefer);
    cmd.AddValue("maxAmpdu", "Use the standard's max A-MPDU size (else ns-3 default 65535 B)", maxAmpdu);
    cmd.AddValue("seed", "RNG seed", seed);
    cmd.AddValue("run", "Run number: selects the STA topology and the ns-3 RNG run", run);
    cmd.AddValue("attempt",
                 "Re-draw ns-3 randomness (backoff, jitter) while keeping the topology",
                 attempt);
    cmd.Parse(argc, argv);

    NS_ABORT_MSG_IF(obssPd < -82 || obssPd > -62, "obssPd must be in [-82, -62]");
    RngSeedManager::SetSeed(seed);
    RngSeedManager::SetRun(run + 100000 * attempt);
    Config::SetDefault("ns3::WifiPhy::DeferToUnsupportedPpdu", BooleanValue(legacyDefer));

    const std::vector<std::string> stds{std1, std2};
    const std::vector<bool> srs{sr1, sr2};
    const uint32_t nBss = 2;
    g_cnt.assign(nBss, BssCounters{});
    g_measureStart = Seconds(warmup);

    // Channel
    auto channel = CreateObject<MultiModelSpectrumChannel>();
    if (prop == "friis")
    {
        auto loss = CreateObject<FriisPropagationLossModel>();
        loss->SetFrequency(5.18e9);
        channel->AddPropagationLossModel(loss);
    }
    else
    {
        // Free-space loss at 1 m for 5.18 GHz is 46.67 dB; indoor exponent beyond 1 m.
        auto loss = CreateObject<LogDistancePropagationLossModel>();
        loss->SetAttribute("Exponent", DoubleValue(exponent));
        loss->SetAttribute("ReferenceDistance", DoubleValue(1.0));
        loss->SetAttribute("ReferenceLoss", DoubleValue(46.67));
        channel->AddPropagationLossModel(loss);
    }
    channel->SetPropagationDelayModel(CreateObject<ConstantSpeedPropagationDelayModel>());

    NodeContainer aps;
    aps.Create(nBss);
    std::vector<NodeContainer> stas(nBss);
    std::vector<NetDeviceContainer> staDevs(nBss);
    std::vector<NetDeviceContainer> apDevs(nBss);

    for (uint32_t b = 0; b < nBss; ++b)
    {
        stas[b].Create(nSta);
        const bool isAx = (stds[b] == "ax");
        NS_ABORT_MSG_IF(!isAx && stds[b] != "ac", "Unknown standard " << stds[b]);

        WifiHelper wifi;
        wifi.SetStandard(isAx ? WIFI_STANDARD_80211ax : WIFI_STANDARD_80211ac);
        if (isAx && srs[b])
        {
            wifi.SetObssPdAlgorithm("ns3::ConstantObssPdAlgorithm",
                                    "ObssPdLevel",
                                    DoubleValue(obssPd));
        }
        if (rateCtrl == "minstrel")
        {
            wifi.SetRemoteStationManager("ns3::MinstrelHtWifiManager");
        }
        else if (rateCtrl == "ideal")
        {
            wifi.SetRemoteStationManager("ns3::IdealWifiManager");
        }
        else
        {
            std::ostringstream mode;
            mode << (isAx ? "HeMcs" : "VhtMcs") << mcs;
            wifi.SetRemoteStationManager("ns3::ConstantRateWifiManager",
                                         "DataMode",
                                         StringValue(mode.str()),
                                         "ControlMode",
                                         StringValue(mode.str()));
        }

        SpectrumWifiPhyHelper phy;
        phy.SetChannel(channel);
        phy.Set("ChannelSettings", StringValue("{36, 20, BAND_5GHZ, 0}"));

        const uint32_t ampdu = maxAmpdu ? (isAx ? 6500631 : 1048575) : 65535;
        WifiMacHelper mac;
        Ssid ssid(std::string("bss-") + std::to_string(b + 1));

        phy.Set("TxPowerStart", DoubleValue(staPower));
        phy.Set("TxPowerEnd", DoubleValue(staPower));
        mac.SetType("ns3::StaWifiMac",
                    "Ssid",
                    SsidValue(ssid),
                    "BE_MaxAmpduSize",
                    UintegerValue(ampdu));
        staDevs[b] = wifi.Install(phy, mac, stas[b]);

        phy.Set("TxPowerStart", DoubleValue(apPower));
        phy.Set("TxPowerEnd", DoubleValue(apPower));
        mac.SetType("ns3::ApWifiMac",
                    "Ssid",
                    SsidValue(ssid),
                    "BE_MaxAmpduSize",
                    UintegerValue(ampdu));
        apDevs[b] = wifi.Install(phy, mac, aps.Get(b));

        auto apDev = DynamicCast<WifiNetDevice>(apDevs[b].Get(0));
        if (isAx)
        {
            // Wi-Fi 6 APs always advertise a BSS color; SR is the knob under study.
            apDev->GetHeConfiguration()->SetAttribute("BssColor", UintegerValue(b + 1));
        }

        apDev->GetPhy()->TraceConnectWithoutContext("PhyTxPsduBegin",
                                                    MakeBoundCallback(&ApPhyTxBegin, b, apPower));
        apDev->GetMac()->TraceConnectWithoutContext("AckedMpdu", MakeBoundCallback(&ApAcked, b));
        apDev->GetMac()->TraceConnectWithoutContext("NAckedMpdu", MakeBoundCallback(&ApNacked, b));
        apDev->GetMac()->TraceConnectWithoutContext("DroppedMpdu",
                                                    MakeBoundCallback(&ApDropped, b));
        if (isAx && srs[b])
        {
            auto hePhy = std::dynamic_pointer_cast<HePhy>(
                apDev->GetPhy()->GetPhyEntity(WIFI_MOD_CLASS_HE));
            hePhy->GetObssPdAlgorithm()->TraceConnectWithoutContext(
                "Reset",
                MakeBoundCallback(&ApObssPdReset, b));
        }
    }

    // Mobility. The STA layout depends only on `run` (its own generator, independent
    // of the ns-3 RNG), so every configuration and every attempt with the same run
    // sees exactly the same topology (paired comparison).
    std::mt19937_64 topoGen(0x5eed0000ULL + run);
    std::uniform_real_distribution<double> unif(0.0, 1.0);
    std::vector<std::vector<Vector>> staPos(nBss);
    MobilityHelper mobility;
    mobility.SetMobilityModel("ns3::ConstantPositionMobilityModel");
    auto alloc = CreateObject<ListPositionAllocator>();
    std::vector<Vector> apPos;
    for (uint32_t b = 0; b < nBss; ++b)
    {
        apPos.emplace_back(b * apDistance, 0.0, 0.0);
        alloc->Add(apPos.back());
    }
    for (uint32_t b = 0; b < nBss; ++b)
    {
        // Direction pointing from this AP towards the other AP
        const double towards = (b == 0) ? 0.0 : M_PI;
        for (uint32_t j = 0; j < nSta; ++j)
        {
            double r = staRadius;
            double theta = 0.0;
            if (placement == "random")
            {
                r = std::max(1.0, staRadius * std::sqrt(unif(topoGen)));
                theta = 2 * M_PI * unif(topoGen);
            }
            else if (placement == "ring")
            {
                theta = 2 * M_PI * j / nSta + M_PI / 4;
            }
            else if (placement == "edge")
            {
                theta = towards;
            }
            else if (placement == "far")
            {
                theta = towards + M_PI;
            }
            else
            {
                NS_ABORT_MSG("Unknown placement " << placement);
            }
            Vector p(apPos[b].x + r * std::cos(theta), apPos[b].y + r * std::sin(theta), 0.0);
            staPos[b].push_back(p);
            alloc->Add(p);
        }
    }
    mobility.SetPositionAllocator(alloc);
    mobility.Install(aps);
    for (uint32_t b = 0; b < nBss; ++b)
    {
        mobility.Install(stas[b]);
    }

    // Internet stack and addressing: one /24 per BSS
    InternetStackHelper internet;
    internet.Install(aps);
    for (uint32_t b = 0; b < nBss; ++b)
    {
        internet.Install(stas[b]);
    }
    std::vector<Ipv4InterfaceContainer> staIf(nBss);
    std::vector<Ipv4InterfaceContainer> apIf(nBss);
    for (uint32_t b = 0; b < nBss; ++b)
    {
        Ipv4AddressHelper addr;
        std::ostringstream net;
        net << "10.1." << (b + 1) << ".0";
        addr.SetBase(net.str().c_str(), "255.255.255.0");
        apIf[b] = addr.Assign(apDevs[b]);
        staIf[b] = addr.Assign(staDevs[b]);
    }

    // Downlink UDP CBR: AP -> each STA
    const double perStaBps = loadMbps * 1e6 / nSta;
    const Time interval = Seconds(payload * 8.0 / perStaBps);
    auto jitter = CreateObject<UniformRandomVariable>();
    jitter->SetStream(2000);
    const Time stop = Seconds(warmup + simTime);
    for (uint32_t b = 0; b < nBss; ++b)
    {
        for (uint32_t j = 0; j < nSta; ++j)
        {
            const uint16_t port = 5000 + j;
            UdpServerHelper server(port);
            auto sApps = server.Install(stas[b].Get(j));
            sApps.Start(Seconds(0.5));
            sApps.Stop(stop);

            UdpClientHelper client(staIf[b].GetAddress(j), port);
            client.SetAttribute("MaxPackets", UintegerValue(0));
            client.SetAttribute("Interval", TimeValue(interval));
            client.SetAttribute("PacketSize", UintegerValue(payload));
            auto cApps = client.Install(aps.Get(b));
            cApps.Start(Seconds(1.0 + jitter->GetValue(0, 0.01)));
            cApps.Stop(stop);
        }
    }

    FlowMonitorHelper fmHelper;
    fmHelper.SetMonitorAttribute("StartTime", TimeValue(Seconds(warmup)));
    fmHelper.SetMonitorAttribute("DelayBinWidth", DoubleValue(0.0001));
    auto monitor = fmHelper.InstallAll();

    Simulator::Stop(stop + MilliSeconds(50));
    Simulator::Run();

    // ---- Collect results ----
    monitor->CheckForLostPackets();
    auto classifier = DynamicCast<Ipv4FlowClassifier>(fmHelper.GetClassifier());
    const auto& stats = monitor->GetFlowStats();

    struct StaResult
    {
        double goodputMbps{0};
        double meanDelayMs{std::nan("")};
        double lossRatio{std::nan("")};
        uint64_t tx{0};
        uint64_t rx{0};
    };

    std::vector<std::vector<StaResult>> sres(nBss, std::vector<StaResult>(nSta));
    std::vector<Histogram> bssDelayHist(nBss, Histogram(0.0001));
    std::vector<double> bssDelaySum(nBss, 0.0);
    std::vector<uint64_t> bssRx(nBss, 0);
    std::vector<uint64_t> bssTx(nBss, 0);

    for (const auto& [flowId, fs] : stats)
    {
        const auto t = classifier->FindFlow(flowId);
        for (uint32_t b = 0; b < nBss; ++b)
        {
            for (uint32_t j = 0; j < nSta; ++j)
            {
                if (t.destinationAddress == staIf[b].GetAddress(j) &&
                    t.sourceAddress == apIf[b].GetAddress(0))
                {
                    auto& r = sres[b][j];
                    r.tx = fs.txPackets;
                    r.rx = fs.rxPackets;
                    r.goodputMbps = fs.rxPackets * payload * 8.0 / simTime / 1e6;
                    r.meanDelayMs = fs.rxPackets ? fs.delaySum.GetSeconds() / fs.rxPackets * 1e3
                                                 : std::nan("");
                    r.lossRatio = fs.txPackets
                                      ? double(fs.txPackets - fs.rxPackets) / fs.txPackets
                                      : std::nan("");
                    bssDelaySum[b] += fs.delaySum.GetSeconds();
                    bssRx[b] += fs.rxPackets;
                    bssTx[b] += fs.txPackets;
                    const auto& h = fs.delayHistogram;
                    for (uint32_t i = 0; i < h.GetNBins(); ++i)
                    {
                        for (uint32_t k = 0; k < h.GetBinCount(i); ++k)
                        {
                            bssDelayHist[b].AddValue((h.GetBinStart(i) + h.GetBinEnd(i)) / 2);
                        }
                    }
                }
            }
        }
    }

    uint32_t assoc = 0;
    for (uint32_t b = 0; b < nBss; ++b)
    {
        for (uint32_t j = 0; j < nSta; ++j)
        {
            auto dev = DynamicCast<WifiNetDevice>(staDevs[b].Get(j));
            if (DynamicCast<StaWifiMac>(dev->GetMac())->IsAssociated())
            {
                assoc++;
            }
        }
    }

    std::ostringstream js;
    js << "{\"cfg\":{\"std1\":\"" << std1 << "\",\"std2\":\"" << std2 << "\",\"sr1\":" << sr1
       << ",\"sr2\":" << sr2 << ",\"obssPd\":" << obssPd << ",\"apDistance\":" << apDistance
       << ",\"nSta\":" << nSta << ",\"staRadius\":" << staRadius << ",\"placement\":\""
       << placement << "\",\"load\":" << loadMbps << ",\"rate\":\"" << rateCtrl
       << "\",\"mcs\":" << mcs << ",\"prop\":\"" << prop << "\",\"exponent\":" << exponent
       << ",\"apPower\":" << apPower << ",\"staPower\":" << staPower
       << ",\"simTime\":" << simTime << ",\"legacyDefer\":" << legacyDefer
       << ",\"maxAmpdu\":" << maxAmpdu << ",\"seed\":" << seed << ",\"run\":" << run
       << ",\"attempt\":" << attempt << "}";
    js << ",\"associated\":" << assoc << ",\"bss\":[";
    for (uint32_t b = 0; b < nBss; ++b)
    {
        const auto& c = g_cnt[b];
        double gp = 0;
        for (const auto& r : sres[b])
        {
            gp += r.goodputMbps;
        }
        const auto& h = bssDelayHist[b];
        const uint64_t mpdus = c.ackedMpdus + c.nackedMpdus;
        js << (b ? "," : "") << "{\"goodput\":" << Num(gp)
           << ",\"meanDelayMs\":" << Num(bssRx[b] ? bssDelaySum[b] / bssRx[b] * 1e3 : std::nan(""))
           << ",\"p50DelayMs\":" << Num(Percentile(h, 0.50) * 1e3)
           << ",\"p95DelayMs\":" << Num(Percentile(h, 0.95) * 1e3)
           << ",\"p99DelayMs\":" << Num(Percentile(h, 0.99) * 1e3)
           << ",\"lossRatio\":" << Num(bssTx[b] ? double(bssTx[b] - bssRx[b]) / bssTx[b] : std::nan(""))
           << ",\"dataPpdus\":" << c.dataPpdus
           << ",\"meanMcs\":" << Num(c.dataPpdus ? c.mcsSum / c.dataPpdus : std::nan(""))
           << ",\"meanTxPowerDbm\":"
           << Num(c.dataPpdus ? c.txPowerSumDbm / c.dataPpdus : std::nan(""))
           << ",\"restrictedFrac\":"
           << Num(c.dataPpdus ? double(c.restrictedPpdus) / c.dataPpdus : std::nan(""))
           << ",\"obssPdResets\":" << c.obssPdResets
           << ",\"mpduFailRatio\":" << Num(mpdus ? double(c.nackedMpdus) / mpdus : std::nan(""))
           << ",\"droppedMpdus\":" << c.droppedMpdus
           << ",\"stalled\":" << ((stop - c.lastDataTx) > Seconds(1) ? 1 : 0) << ",\"sta\":[";
        for (uint32_t j = 0; j < nSta; ++j)
        {
            const auto& r = sres[b][j];
            const auto& p = staPos[b][j];
            const auto& other = apPos[1 - b];
            const double dOwn = CalculateDistance(p, apPos[b]);
            const double dOther = CalculateDistance(p, other);
            js << (j ? "," : "") << "{\"goodput\":" << Num(r.goodputMbps)
               << ",\"meanDelayMs\":" << Num(r.meanDelayMs) << ",\"lossRatio\":"
               << Num(r.lossRatio) << ",\"dOwn\":" << Num(dOwn) << ",\"dOther\":" << Num(dOther)
               << "}";
        }
        js << "]}";
    }
    js << "]}";
    std::cout << "RESULT " << js.str() << std::endl;

    Simulator::Destroy();
    return 0;
}
